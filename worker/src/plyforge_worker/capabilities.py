"""What the worker tells the instance about the machine it runs on."""

import os
import platform
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from plyforge_protocol import (
    MAX_SYZYGY_PIECES,
    MIN_SYZYGY_PIECES,
    Capabilities,
    CoreLayout,
    operating_system,
)
from plyforge_worker.toolchain import Runner, Toolchain, probe_toolchain, run_tool

if TYPE_CHECKING:
    from collections.abc import Sequence


def _linux_cpu(cpuinfo: Path) -> str | None:
    try:
        text = cpuinfo.read_text(errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key.strip() in {"model name", "Hardware", "Processor"} and value.strip():
            return value.strip()
    return None


def cpu_name() -> str | None:
    """The CPU's model name as the operating system gives it, if it can tell."""
    name = _linux_cpu(Path("/proc/cpuinfo")) if sys.platform == "linux" else None
    return (name or platform.processor())[:200] or None


def ram_mb() -> int | None:
    """The machine's memory in MB, if it can tell."""
    if sys.platform == "win32":
        return _windows_ram_mb()
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
    except ValueError, OSError, AttributeError:
        return None
    return (pages * page_size) // 2**20 if pages > 0 and page_size > 0 else None


def _windows_ram_mb() -> int | None:
    import ctypes  # noqa: PLC0415  # Windows only

    class MemoryStatus(ctypes.Structure):
        _fields_ = (  # ctypes reads the class attribute
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        )

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    windll = getattr(ctypes, "windll", None)
    if windll is None or not windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return status.ullTotalPhys // 2**20


# A Syzygy WDL table's name: its pieces, such as `KQvKR`, white's then black's.
_SYZYGY_TABLE = re.compile(r"^[KQRBNP]+v[KQRBNP]+$")
# The first bytes of every Syzygy WDL table, as Stockfish's and fastchess's probers check.
_WDL_MAGIC = bytes([0x71, 0xE8, 0x23, 0x5D])


def _is_wdl_table(path: Path) -> bool:
    try:
        with path.open("rb") as file:
            return file.read(len(_WDL_MAGIC)) == _WDL_MAGIC
    except OSError:
        return False


def syzygy_dirs(text: str) -> tuple[Path, ...]:
    """Syzygy table directories, separated in `text` as in PATH."""
    return tuple(Path(directory) for directory in text.split(os.pathsep) if directory)


def syzygy_pieces(dirs: Sequence[Path]) -> int | None:
    """The most pieces of any WDL table (`*.rtbw`, starting with the WDL magic bytes) in
    the directories `dirs`; None when there are none."""
    most = 0
    for directory in dirs:
        try:
            entries = list(directory.iterdir())
        except OSError:
            continue
        tables = [
            entry.stem
            for entry in entries
            if entry.suffix == ".rtbw" and _SYZYGY_TABLE.match(entry.stem) and _is_wdl_table(entry)
        ]
        most = max([most, *(len(name) - 1 for name in tables)])
    if most < MIN_SYZYGY_PIECES:
        return None
    return min(most, MAX_SYZYGY_PIECES)


@dataclass(frozen=True)
class ProbeOptions:
    """The operator's say over what the worker reports."""

    threads: int
    # The CPUs it plays on, one per thread, where it pins them.
    cpus: tuple[int, ...] | None = None
    # Pin a C compiler pair's paths.
    cc: str | None = None
    cxx: str | None = None
    # Tools to leave out, such as `clang`.
    hidden: frozenset[str] = frozenset()
    # Syzygy table directories.
    syzygy: tuple[Path, ...] = ()
    # The Core classes and the cores it plays on.
    layout: CoreLayout | None = None


@dataclass(frozen=True)
class Machine:
    """What the probes found: the Capabilities sent to the instance, and the local
    details behind them that the worker builds and plays with."""

    capabilities: Capabilities
    toolchain: Toolchain
    # The Syzygy table directories, absolute, when they hold any tables.
    syzygy: tuple[Path, ...] = ()


def machine_of(
    options: ProbeOptions, toolchain: Toolchain, platform_name: str = sys.platform
) -> Machine:
    os_name = operating_system(platform_name)
    if os_name is None:
        raise RuntimeError(f"Workers don't run on {platform_name}.")
    pieces = syzygy_pieces(options.syzygy)
    return Machine(
        capabilities=Capabilities(
            os=os_name,
            arch=platform.machine(),
            threads=options.threads,
            cpu=cpu_name(),
            cpus=os.cpu_count(),
            ram_mb=ram_mb(),
            tools=toolchain.versions(),
            cpu_flags=toolchain.cpu_flags(),
            syzygy=pieces,
            cpu_list=None if options.cpus is None else list(options.cpus),
            topology=options.layout,
        ),
        toolchain=toolchain,
        # Absolute: fastchess runs in a directory of its own, not where the worker was
        # started.
        syzygy=() if pieces is None else tuple(d.absolute() for d in options.syzygy),
    )


async def probe_machine(options: ProbeOptions, run: Runner = run_tool) -> Machine:
    """Probe the toolchain, running its commands with `run`, and the machine."""
    toolchain = await probe_toolchain(run, cc=options.cc, cxx=options.cxx, hidden=options.hidden)
    return machine_of(options, toolchain)
