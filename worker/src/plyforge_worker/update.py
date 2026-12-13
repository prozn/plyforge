"""Relaunching the worker as the instance's version, so its owner never updates it by
hand: `uvx plyforge-worker@<version>` with the same arguments.

Before replacing itself, the worker has uvx fetch that version and checks it reports
that version. A version uvx can't give, as when it isn't on PyPI or the network is
down, leaves the worker running as it is, rather than exiting into a service manager
that would start it, and fail, again and again.
"""

import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

# How long uvx may take to fetch a version and report it: a download, then a start.
CHECK_SECONDS = 600


class RelaunchError(Exception):
    """The worker can't relaunch as the instance's version."""


def relaunch_command(
    version: str, argv: Sequence[str], which: Callable[[str], str | None] = shutil.which
) -> list[str]:
    """The command that runs `plyforge-worker` at `version` with the arguments `argv`.
    Raises RelaunchError if uvx isn't on the PATH."""
    uvx = which("uvx")
    if uvx is None:
        raise RelaunchError("uvx isn't on the PATH: install uv, or update the worker by hand")
    return [uvx, f"plyforge-worker@{version}", *argv]


def check_version(
    command: Sequence[str],
    version: str,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> None:
    """Have the relaunch `command` fetch its worker and report its version. Raises
    RelaunchError unless that is `version`."""
    check = [*command[:2], "--version"]
    try:
        done = run(check, capture_output=True, text=True, timeout=CHECK_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RelaunchError(f"can't run {command[0]}: {error}") from error
    if done.returncode != 0:
        output = (done.stderr or done.stdout).strip().splitlines()
        raise RelaunchError(f"uvx can't get plyforge-worker {version}: {' '.join(output[-3:])}")
    if (reported := done.stdout.strip()) != version:
        raise RelaunchError(f"uvx gave plyforge-worker {reported}, not {version}")


def relaunch(version: str) -> NoReturn:
    """Replace this process with the worker at `version`, run with the same arguments,
    once uvx has shown it gives that version. Windows has no `exec` that keeps the
    process, so there the worker runs the new one and exits with its status. Raises
    RelaunchError if it can't."""
    command = relaunch_command(version, sys.argv[1:])
    check_version(command, version)
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        if sys.platform == "win32":
            sys.exit(subprocess.call(command))
        os.execv(command[0], command)  # noqa: S606  # uvx and the worker's own args
    except OSError as error:
        raise RelaunchError(f"can't run {command[0]}: {error}") from error
