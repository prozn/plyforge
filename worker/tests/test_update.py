"""The command a worker relaunches with, as the instance's version, and the check that
it gives that version before the worker replaces itself."""

import subprocess
from typing import TYPE_CHECKING

import pytest

from plyforge_worker.update import RelaunchError, check_version, relaunch_command

if TYPE_CHECKING:
    from collections.abc import Callable

type Run = Callable[..., subprocess.CompletedProcess[str]]

UVX = "/usr/local/bin/uvx"
COMMAND = [UVX, "plyforge-worker@0.2.0", "--threads", "4"]


def on_path(name: str) -> str | None:
    return UVX if name == "uvx" else None


def test_it_relaunches_with_uvx_at_the_version_with_the_same_arguments() -> None:
    assert relaunch_command("0.2.0", ["--threads", "4"], on_path) == COMMAND


def test_without_uvx_it_cant_relaunch() -> None:
    with pytest.raises(RelaunchError, match="uvx"):
        relaunch_command("0.2.0", [], lambda _: None)


def uvx_answering(
    returncode: int, stdout: str = "", stderr: str = ""
) -> tuple[list[list[str]], Run]:
    """A fake `subprocess.run` for uvx, and the commands it was given."""
    calls: list[list[str]] = []

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    return calls, run


def test_the_check_asks_the_relaunched_worker_for_its_version() -> None:
    calls, run = uvx_answering(0, "0.2.0\n")

    check_version(COMMAND, "0.2.0", run)

    assert calls == [[UVX, "plyforge-worker@0.2.0", "--version"]]


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "error"),
    [
        # Not on PyPI, or the network is down.
        (1, "", "error: No solution found when resolving tool dependencies", "can't get"),
        (0, "0.1.0\n", "", "gave plyforge-worker 0.1.0, not 0.2.0"),
    ],
)
def test_a_version_uvx_cant_give_stops_the_relaunch(
    returncode: int, stdout: str, stderr: str, error: str
) -> None:
    _, run = uvx_answering(returncode, stdout, stderr)

    with pytest.raises(RelaunchError, match=error):
        check_version(COMMAND, "0.2.0", run)
