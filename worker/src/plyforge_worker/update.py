"""Relaunching the worker as the instance's version, so its owner never updates it by
hand: `uvx plyforge-worker@<version>` with the same arguments.

A relaunch marks the new process with the version it was launched as. If that process
still finds itself on another version than the instance's, as when the version isn't
on PyPI, it carries on rather than relaunching again and again.
"""

import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

# Set in the relaunched process's environment: the version it was relaunched as.
RELAUNCHED_AS_ENV = "PLYFORGE_WORKER_RELAUNCHED_AS"


class RelaunchError(Exception):
    """The worker can't relaunch as the instance's version."""


def relaunch_command(
    version: str,
    argv: Sequence[str],
    environ: Mapping[str, str],
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    """The command that runs `plyforge-worker` at `version` with the arguments `argv`.
    Raises RelaunchError if uvx isn't on the PATH, or this process was itself relaunched
    as `version`: the relaunch didn't give that version."""
    if environ.get(RELAUNCHED_AS_ENV) == version:
        raise RelaunchError(
            f"already relaunched as plyforge-worker@{version}, which didn't give that version"
        )
    uvx = which("uvx")
    if uvx is None:
        raise RelaunchError("uvx isn't on the PATH: install uv, or update the worker by hand")
    return [uvx, f"plyforge-worker@{version}", *argv]


def relaunch(version: str) -> NoReturn:
    """Replace this process with the worker at `version`, run with the same arguments.
    Windows has no `exec` that keeps the process, so there the worker runs the new one
    and exits with its status. Raises RelaunchError if it can't."""
    command = relaunch_command(version, sys.argv[1:], os.environ)
    environ = {**os.environ, RELAUNCHED_AS_ENV: version}
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        if sys.platform == "win32":
            sys.exit(subprocess.call(command, env=environ))
        os.execve(command[0], command, environ)  # noqa: S606  # uvx and the worker's own args
    except OSError as error:
        raise RelaunchError(f"can't run {command[0]}: {error}") from error
