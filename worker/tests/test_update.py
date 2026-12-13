"""The command a worker relaunches with, as the instance's version."""

import pytest

from plyforge_worker.update import RELAUNCHED_AS_ENV, RelaunchError, relaunch_command

UVX = "/usr/local/bin/uvx"


def on_path(name: str) -> str | None:
    return UVX if name == "uvx" else None


def test_it_relaunches_with_uvx_at_the_version_with_the_same_arguments() -> None:
    command = relaunch_command("0.2.0", ["--threads", "4"], {}, on_path)

    assert command == [UVX, "plyforge-worker@0.2.0", "--threads", "4"]


def test_a_worker_relaunched_as_a_version_doesnt_relaunch_as_it_again() -> None:
    """The relaunch didn't give that version, as when it isn't released: no loop."""
    with pytest.raises(RelaunchError, match="already relaunched"):
        relaunch_command("0.2.0", [], {RELAUNCHED_AS_ENV: "0.2.0"}, on_path)

    later = relaunch_command("0.3.0", [], {RELAUNCHED_AS_ENV: "0.2.0"}, on_path)
    assert later[1] == "plyforge-worker@0.3.0"


def test_without_uvx_it_cant_relaunch() -> None:
    with pytest.raises(RelaunchError, match="uvx"):
        relaunch_command("0.2.0", [], {}, lambda _: None)
