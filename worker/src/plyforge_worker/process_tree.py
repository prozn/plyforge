"""Running a command that starts processes of its own, such as `make`, so that cancelling
it ends them too."""

import contextlib
import logging
import os
import signal
import subprocess
import sys
from functools import partial
from typing import TYPE_CHECKING

import anyio

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
    from pathlib import Path

    from anyio.abc import Process

logger = logging.getLogger(__name__)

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
    async with _started_tree(command, cwd, env) as (process, kill_tree):
        output = bytearray()
        try:
            if process.stdout is not None:
                async for chunk in process.stdout:
                    output += chunk
            returncode = await process.wait()
        except BaseException:
            try:
                kill_tree()
            except OSError as error:
                logger.warning("Can't end all that %s started: %s", command[0], error)
            # They inherited the output pipe, so it ends when the last of them has. One
            # whose output went elsewhere isn't waited for, but was killed with the rest.
            if process.stdout is not None:
                with anyio.move_on_after(_KILL_SECONDS, shield=True):
                    async for _ in process.stdout:
                        pass
            raise
    return subprocess.CompletedProcess(command, returncode, bytes(output))


@contextlib.asynccontextmanager
async def _started_tree(
    command: Sequence[str], cwd: Path | None, env: Mapping[str, str]
) -> AsyncGenerator[tuple[Process, Callable[[], None]]]:
    """Start `command`, and give it with a function that kills it and all it started: a
    process group on POSIX. On Windows it is a job, since MSYS2's make and shells leave
    processes whose parent is gone, which a walk from parent to child misses."""
    if sys.platform == "win32":
        from plyforge_worker import windows  # noqa: PLC0415  # Windows only

        with windows.new_job() as job:
            async with await anyio.open_process(
                list(command),
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                creationflags=windows.CREATE_SUSPENDED,
            ) as process:
                try:
                    # Before it runs, so that all it starts are in the job too.
                    windows.assign_to_job(job, process.pid)
                    windows.start_suspended(process.pid, None)
                except BaseException:
                    # Leaving the block waits for it to end, which suspended it never does.
                    with contextlib.suppress(OSError):
                        process.kill()
                    raise
                yield process, partial(windows.terminate_job, job)
    else:
        async with await anyio.open_process(
            list(command),
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as process:
            yield process, partial(_kill_group, process.pid)


def _kill_group(leader: int) -> None:
    if sys.platform != "win32":
        # Every process in the group has ended already, or on macOS is a zombie.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(leader, signal.SIGKILL)
