"""Starting fastchess, engines and benches on the worker's CPUs.

Given a CPU list, a process gets a hard affinity mask over it before it runs, which
its children inherit. On Linux it starts through `plyforge_worker.pin`, which sets its
own mask and then execs the command. On Windows it is created suspended, given the mask
and resumed. Every process the worker starts on Windows also opts out of EcoQoS, which
would otherwise let Windows move it to E-cores or slow it down.
"""

import logging
import subprocess
import sys
from typing import TYPE_CHECKING

import anyio

from plyforge_worker.cpus import format_cpu_list

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from anyio.abc import Process

logger = logging.getLogger(__name__)

# How often the worker looks for new engines under fastchess on Windows: often, since
# an engine runs under EcoQoS until it is found.
CHILD_SCAN_SECONDS = 0.2


def _pinned_command(command: Sequence[str], cpus: Sequence[int]) -> list[str]:
    # -P: the current directory, which may be an engine's checkout, stays off the path;
    # the user site and PYTHONPATH, where the worker itself may be installed, stay on it.
    return [sys.executable, "-P", "-m", "plyforge_worker.pin", format_cpu_list(cpus), *command]


async def open_process(
    command: Sequence[str],
    *,
    cpus: Sequence[int] | None,
    cwd: Path | None = None,
) -> Process:
    """Start `command` on `cpus`, or anywhere the worker may run when None, with stdin
    closed and stderr merged into stdout."""
    if sys.platform == "win32":
        from plyforge_worker import windows  # noqa: PLC0415  # Windows only

        process = await anyio.open_process(
            list(command),
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=windows.CREATE_SUSPENDED,
        )
        try:
            windows.start_suspended(process.pid, cpus)
        except OSError:
            process.kill()
            await process.aclose()
            raise
        return process
    if cpus is not None and sys.platform == "linux":
        command = _pinned_command(command, cpus)
    return await anyio.open_process(
        list(command),
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


async def run_process(
    command: Sequence[str], *, cpus: Sequence[int] | None, cwd: Path
) -> tuple[int, str]:
    """Run `command` on `cpus` to the end: its exit code and output."""
    async with await open_process(command, cpus=cpus, cwd=cwd) as process:
        output = bytearray()
        if process.stdout is not None:
            async for chunk in process.stdout:
                output += chunk
        returncode = await process.wait()
    return returncode, output.decode(errors="replace")


async def keep_children_out_of_ecoqos(process: Process) -> None:
    """On Windows, opt each new child of `process`, such as fastchess's engines, out of
    EcoQoS, until cancelled. Children inherit the affinity mask but not the opt-out, so
    it is set on each one after launch. A failure is tried again at the next scan."""
    if sys.platform != "win32":
        return
    from plyforge_worker import windows  # noqa: PLC0415  # Windows only

    opted_out: set[int] = set()
    warned = False
    while True:
        try:
            children = windows.child_pids(process.pid)
        except OSError as error:
            if not warned:
                logger.warning("Can't list fastchess's engines, still trying: %s", error)
                warned = True
            children = opted_out
        for pid in children - opted_out:
            try:
                windows.opt_out_of_ecoqos(pid)
            except OSError as error:  # it may have exited already
                logger.debug("Can't opt process %d out of EcoQoS yet: %s", pid, error)
            else:
                opted_out.add(pid)
        opted_out &= children
        await anyio.sleep(CHILD_SCAN_SECONDS)
