"""The `plyforge-worker` command.

    uvx plyforge-worker --url https://plyforge.example --token plfw_...

The first run saves the URL, the token and a new worker UUID, so later runs need
no arguments. Every option has a matching `PLYFORGE_*` environment variable.
"""

import argparse
import logging
import os
import sys
from pathlib import Path

import anyio
import httpx2

from plyforge_protocol import Compiler
from plyforge_worker.capabilities import ProbeOptions, probe_machine
from plyforge_worker.config import ConfigError, default_home, load_or_create
from plyforge_worker.instance import InstanceProblem
from plyforge_worker.toolchain import ToolchainError
from plyforge_worker.worker import WORKER_VERSION, Worker


def _parser() -> argparse.ArgumentParser:
    env = os.environ.get
    parser = argparse.ArgumentParser(prog="plyforge-worker")
    parser.add_argument("--version", action="version", version=WORKER_VERSION)
    parser.add_argument("--url", default=env("PLYFORGE_URL"), help="the instance's URL")
    parser.add_argument("--token", default=env("PLYFORGE_TOKEN"), help="a worker token")
    parser.add_argument("--name", default=env("PLYFORGE_NAME"), help="defaults to the hostname")
    parser.add_argument(
        "--threads",
        type=int,
        default=int(env("PLYFORGE_THREADS") or os.cpu_count() or 1),
        help="CPU threads to play games on",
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
        default=env("PLYFORGE_SYZYGY"),
        help="Syzygy table directories, separated as in PATH",
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=default_home(),
        help="where the config and caches live (PLYFORGE_WORKER_HOME)",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        stream=sys.stdout, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    if (args.cc is None) != (args.cxx is None):
        sys.exit("plyforge-worker: --cc and --cxx go together.")
    try:
        config = load_or_create(args.home, url=args.url, token=args.token, name=args.name)
    except ConfigError as error:
        sys.exit(f"plyforge-worker: {error}")
    options = ProbeOptions(
        threads=args.threads,
        cc=args.cc,
        cxx=args.cxx,
        hidden=frozenset(args.hide),
        syzygy=args.syzygy,
    )

    async def run() -> None:
        async with httpx2.AsyncClient(base_url=config.url, timeout=60) as http:
            worker = Worker(config, http=http, home=args.home, probe=lambda: probe_machine(options))
            await worker.run()

    try:
        anyio.run(run)
    except InstanceProblem as problem:
        sys.exit(f"plyforge-worker: {problem.detail}")
    except ToolchainError as error:
        sys.exit(f"plyforge-worker: {error}")
    except KeyboardInterrupt:
        sys.exit(130)
