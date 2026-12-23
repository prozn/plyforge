"""Running a command that starts processes of its own, such as `make`, so that cancelling
it ends them too."""

import contextlib
import os
import signal
import subprocess
import sys
from typing import TYPE_CHECKING

import anyio

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from anyio.abc import Process

# How long to wait for killed processes to be gone. They end at once unless the kernel
# holds one up, such as on a slow disk.
_KILL_SECONDS = 10


async def run_process_tree(
    command: Sequence[str], *, cwd: Path | None, env: Mapping[str, str]
) -> subprocess.CompletedProcess[bytes]:
    """Run `command` with stdin closed and return its exit code and its output, stderr
    merged into stdout. When cancelled, kill it and every process it started, and wait
    until none holds its output, so they no longer write to `cwd`. Raises OSError if it
    can't be started."""
    async with await anyio.open_process(
        list(command),
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        start_new_session=True,  # its own process group, to kill as one; no-op on Windows
    ) as process:
        output = bytearray()
        try:
            if process.stdout is not None:
                async for chunk in process.stdout:
                    output += chunk
            returncode = await process.wait()
        except BaseException:
            with anyio.move_on_after(_KILL_SECONDS, shield=True):
                await _kill_tree(process)
            raise
    return subprocess.CompletedProcess(command, returncode, bytes(output))


async def _kill_tree(process: Process) -> None:
    """Kill `process`, started in a session of its own, and all it started, and wait
    until none holds its output."""
    if sys.platform == "win32":
        # It finds the children by their parent, so it runs before anything is killed.
        with contextlib.suppress(OSError):
            await anyio.run_process(["taskkill", "/T", "/F", "/PID", str(process.pid)], check=False)
    else:
        # Every process in the group has ended already, or on macOS is a zombie.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    # They inherited the output pipe, so it ends when the last of them has. One whose
    # output went elsewhere isn't waited for, but it was killed with the rest.
    if process.stdout is not None:
        async for _ in process.stdout:
            pass
