"""The `plyforge-worker` command.

    uvx plyforge-worker --url https://plyforge.example --token plfw_...

The first run saves the URL, the token and a new worker UUID, so later runs need
no arguments. Every option has a matching `PLYFORGE_*` environment variable.

Once no Batch is playing, a worker on another version than its instance's relaunches as
`uvx plyforge-worker@<instance version>`. `--no-auto-update` turns that off, and is saved
like the URL: the worker keeps working while the instance accepts its protocol version,
and `--auto-update` turns it back on.

By default it plays on one CPU per physical core of the machine's fastest Core class,
leaving SMT siblings and slower cores idle: `--threads`, `--cores all` and `--cpus`
change that.

Networks and Books are kept in a file cache of 2 GB, which `--file-cache-size` changes.
`plyforge-worker --clear-caches` empties it and the cache of built engines, then exits.
"""

import argparse
import logging
import os
import re
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
import httpx2

from plyforge_protocol import Compiler
from plyforge_worker.builds import binary_cache_dir
from plyforge_worker.capabilities import ProbeOptions, probe_machine, syzygy_dirs
from plyforge_worker.config import ConfigError, default_home, load_or_create
from plyforge_worker.cpus import (
    Cores,
    CpuChoiceError,
    CpuListError,
    CpuRequest,
    choose_cpus,
    core_layout,
    parse_cpu_list,
    probe_topology,
)
from plyforge_worker.files import DEFAULT_FILE_CACHE_BYTES, file_cache_dir
from plyforge_worker.instance import InstanceProblem
from plyforge_worker.toolchain import ToolchainError
from plyforge_worker.worker import WORKER_VERSION, Worker

if TYPE_CHECKING:
    from collections.abc import Mapping

    from plyforge_protocol import CoreLayout
    from plyforge_worker.cpus import CpuPlan

logger = logging.getLogger(__name__)


def _cpu_list(text: str) -> tuple[int, ...]:
    try:
        return parse_cpu_list(text)
    except CpuListError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


_SIZE = re.compile(r"^(?P<number>\d+)\s*(?P<unit>[KMG]?)B?$", re.IGNORECASE)
_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}


def _size(text: str) -> int:
    """A size in bytes, such as `4096`, `500M` or `2GB`; K, M and G count in 1024s."""
    match = _SIZE.match(text.strip())
    if match is None:
        raise argparse.ArgumentTypeError(f"{text!r} is not a size such as 500M or 2G")
    return int(match["number"]) * _UNITS[match["unit"].upper()]


def _switch(value: str | None) -> bool | None:
    """An on-or-off environment variable: off when it is 0, false, no or off, on when
    it is set to anything else, and None when it isn't set."""
    if value is None or not value.strip():
        return None
    return value.strip().lower() not in {"0", "false", "no", "off"}


def parser(environ: Mapping[str, str] = os.environ) -> argparse.ArgumentParser:
    """The command's options, defaulting to their `PLYFORGE_*` variables in `environ`."""
    env = environ.get
    parser = argparse.ArgumentParser(prog="plyforge-worker")
    parser.add_argument("--version", action="version", version=WORKER_VERSION)
    parser.add_argument("--url", default=env("PLYFORGE_URL"), help="the instance's URL")
    parser.add_argument("--token", default=env("PLYFORGE_TOKEN"), help="a worker token")
    parser.add_argument("--name", default=env("PLYFORGE_NAME"), help="defaults to the hostname")
    parser.add_argument(
        "--auto-update",
        action=argparse.BooleanOptionalAction,
        default=None if (off := _switch(env("PLYFORGE_NO_AUTO_UPDATE"))) is None else not off,
        help="relaunch as the instance's version when it differs; on unless turned off, "
        "which is saved (PLYFORGE_NO_AUTO_UPDATE=1 turns it off and 0 back on)",
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=env("PLYFORGE_THREADS"),
        help="CPU threads to play games on: by default one per physical core of the fastest cores",
    )
    parser.add_argument(
        "--cores",
        type=Cores,
        choices=list(Cores),
        default=env("PLYFORGE_CORES") or Cores.FAST,
        help="play on the fastest Core class only, or on every class, fastest first",
    )
    parser.add_argument(
        "--cpus",
        type=_cpu_list,
        default=env("PLYFORGE_CPUS"),
        help="exactly the CPUs to play on, such as 0,2,4-7; the only way to use SMT "
        "siblings (not on macOS)",
    )
    parser.add_argument("--cc", default=env("PLYFORGE_CC"), help="the C compiler's path")
    parser.add_argument("--cxx", default=env("PLYFORGE_CXX"), help="the C++ compiler's path")
    parser.add_argument(
        "--hide",
        action="append",
        choices=[c.value for c in Compiler],
        default=[h for h in (env("PLYFORGE_HIDE") or "").split(",") if h],
        help="a compiler not to use or report; repeat for more (PLYFORGE_HIDE, comma-separated)",
    )
    parser.add_argument(
        "--syzygy",
        type=syzygy_dirs,
        default=env("PLYFORGE_SYZYGY"),
        help="Syzygy table directories, separated as in PATH",
    )
    parser.add_argument(
        "--file-cache-size",
        type=_size,
        default=env("PLYFORGE_FILE_CACHE_SIZE") or DEFAULT_FILE_CACHE_BYTES,
        help="the most the cache of Networks and Books may hold, such as 500M or 2G; "
        "least recently used files go first (default 2G)",
    )
    parser.add_argument(
        "--clear-caches",
        action="store_true",
        help="empty the caches of built engines and of Networks and Books, then exit",
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=default_home(),
        help="where the config and caches live (PLYFORGE_WORKER_HOME)",
    )
    return parser


def clear_caches(home: Path) -> None:
    """Empty the binary cache and the file cache, leaving the config alone. Raises
    OSError if anything in them couldn't be removed."""
    for cache in (binary_cache_dir(home), file_cache_dir(home)):
        try:
            shutil.rmtree(cache)
        except FileNotFoundError:
            continue  # empty already


def cpu_request(args: argparse.Namespace) -> CpuRequest:
    return CpuRequest(threads=args.threads, cores=args.cores, cpus=args.cpus)


def _choose_cpus(args: argparse.Namespace) -> tuple[CpuPlan, CoreLayout]:
    """The CPUs to play on and the Core classes they lie in, logging the topology and
    what the worker leaves idle."""
    topology = probe_topology()
    logger.info("CPU topology (%s): %s", topology.source, topology.describe())
    try:
        plan = choose_cpus(topology, cpu_request(args))
    except CpuChoiceError as error:
        sys.exit(f"plyforge-worker: {error}")
    logger.info("%s", plan.describe())
    if plan.smt_unknown:
        logger.warning(
            "Can't tell which CPUs are SMT siblings, so each counts as a core and the "
            "worker may play on both threads of one: choose with --threads or --cpus"
        )
    return plan, core_layout(topology, plan)


def _opt_out_of_ecoqos() -> None:
    """On Windows, keep the worker out of EcoQoS, which can move a process to E-cores or
    slow it down. It covers the worker alone: Windows doesn't pass the opt-out to child
    processes, so fastchess, its engines and benches are opted out one by one. A failure
    only warns: the worker still plays."""
    if sys.platform != "win32":
        return
    from plyforge_worker import windows  # noqa: PLC0415  # Windows only

    try:
        windows.opt_out_of_ecoqos()
    except OSError as error:
        logger.warning("Can't opt the worker out of EcoQoS: %s", error)


def main(argv: list[str] | None = None) -> None:
    args = parser().parse_args(argv)
    logging.basicConfig(
        stream=sys.stdout, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    if args.clear_caches:
        try:
            clear_caches(args.home)
        except OSError as error:
            sys.exit(f"plyforge-worker: can't clear the caches: {error}")
        logger.info("Cleared the binary and file caches in %s", args.home)
        sys.exit(0)
    if (args.cc is None) != (args.cxx is None):
        sys.exit("plyforge-worker: --cc and --cxx go together.")
    try:
        config = load_or_create(
            args.home,
            url=args.url,
            token=args.token,
            name=args.name,
            auto_update=args.auto_update,
        )
    except ConfigError as error:
        sys.exit(f"plyforge-worker: {error}")
    plan, layout = _choose_cpus(args)
    _opt_out_of_ecoqos()
    options = ProbeOptions(
        threads=plan.threads,
        cpus=plan.cpus,
        cc=args.cc,
        cxx=args.cxx,
        hidden=frozenset(args.hide),
        syzygy=args.syzygy or (),
        layout=layout,
    )

    async def run() -> None:
        async with httpx2.AsyncClient(base_url=config.url, timeout=60) as http:
            worker = Worker(
                config,
                http=http,
                home=args.home,
                probe=lambda: probe_machine(options),
                file_cache_bytes=args.file_cache_size,
            )
            await worker.run()

    try:
        anyio.run(run)
    except InstanceProblem as problem:
        sys.exit(f"plyforge-worker: {problem.detail}")
    except ToolchainError as error:
        sys.exit(f"plyforge-worker: {error}")
    except KeyboardInterrupt:
        sys.exit(130)
