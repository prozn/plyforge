"""The worker's CPU options, given as flags or as `PLYFORGE_*` environment variables."""

import os
import sys
from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from plyforge_worker.cli import cpu_request, main, parser
from plyforge_worker.cpus import Cores, CpuRequest

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


def test_without_options_the_worker_chooses() -> None:
    assert cpu_request(parser({}).parse_args([])) == CpuRequest()


def test_flags_set_threads_cores_and_cpus() -> None:
    args = parser({}).parse_args(["--threads", "4", "--cores", "all", "--cpus", "0,2-4"])

    assert cpu_request(args) == CpuRequest(threads=4, cores=Cores.ALL, cpus=(0, 2, 3, 4))


def test_environment_variables_set_them_too() -> None:
    environ = {"PLYFORGE_THREADS": "2", "PLYFORGE_CORES": "all", "PLYFORGE_CPUS": "1,3"}

    assert cpu_request(parser(environ).parse_args([])) == CpuRequest(2, Cores.ALL, (1, 3))


def test_flags_win_over_environment_variables() -> None:
    args = parser({"PLYFORGE_CPUS": "1,3"}).parse_args(["--cpus", "5"])

    assert cpu_request(args).cpus == (5,)


@pytest.mark.parametrize("argv", [["--cpus", "0,x"], ["--cpus", "3-1"], ["--cores", "slow"]])
def test_a_malformed_option_stops_the_worker(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        parser({}).parse_args(argv)


@pytest.mark.parametrize(
    ("text", "size"),
    [("2G", 2 * 1024**3), ("500M", 500 * 1024**2), ("750MB", 750 * 1024**2), ("4096", 4096)],
)
def test_the_file_cache_size_takes_bytes_or_a_unit(text: str, size: int) -> None:
    assert parser({}).parse_args(["--file-cache-size", text]).file_cache_size == size


def test_the_file_cache_is_2_gb_unless_set_by_flag_or_environment() -> None:
    assert parser({}).parse_args([]).file_cache_size == 2 * 1024**3
    environ = {"PLYFORGE_FILE_CACHE_SIZE": "1G"}
    assert parser(environ).parse_args([]).file_cache_size == 1024**3


@pytest.mark.parametrize("text", ["lots", "-1G", "2T2"])
def test_a_malformed_file_cache_size_stops_the_worker(text: str) -> None:
    with pytest.raises(SystemExit):
        parser({}).parse_args(["--file-cache-size", text])


def test_one_command_clears_the_binary_and_file_caches(tmp_path: Path) -> None:
    home = tmp_path / "worker"
    built = home / "builds" / "stub-1a2b3c4d5e6f-0123" / "src" / "stub-1a2b3c4d5e6f"
    built.parent.mkdir(parents=True)
    built.write_bytes(b"\x7fELF")
    cached = home / "files" / ("a" * 64)
    partial = home / "files" / ".partial" / ("b" * 64)
    partial.parent.mkdir(parents=True)
    cached.write_text("startpos\n")
    partial.write_text("start")
    config = home / "config.json"
    config.write_text("{}")

    with pytest.raises(SystemExit) as stopped:
        main(["--home", str(home), "--clear-caches"])

    assert stopped.value.code in {0, None}
    assert not (home / "builds").exists()
    assert not (home / "files").exists()
    assert config.read_text() == "{}"  # the worker's config stays


@contextmanager
def unremovable(file: Path) -> Generator[None]:
    """While inside, `file` can't be removed: on Windows because it is open, elsewhere
    because its directory is read-only."""
    if sys.platform == "win32":
        with file.open():
            yield
    else:
        file.parent.chmod(0o500)
        try:
            yield
        finally:
            file.parent.chmod(0o700)


@pytest.mark.skipif(
    sys.platform != "win32" and os.geteuid() == 0, reason="root may remove any file"
)
def test_clearing_caches_it_cannot_remove_stops_with_an_error(tmp_path: Path) -> None:
    home = tmp_path / "worker"
    locked = home / "files" / "inside" / ("a" * 64)
    locked.parent.mkdir(parents=True)
    locked.write_text("startpos\n")

    with unremovable(locked), pytest.raises(SystemExit) as stopped:
        main(["--home", str(home), "--clear-caches"])

    assert isinstance(stopped.value.code, str)
    assert "can't clear the caches" in stopped.value.code


@pytest.mark.parametrize(
    ("argv", "environ", "auto_update"),
    [
        ([], {}, None),  # as the saved config says
        (["--no-auto-update"], {}, False),
        (["--auto-update"], {}, True),
        ([], {"PLYFORGE_NO_AUTO_UPDATE": "1"}, False),
        # Turns it back on, over a saved setting, as the worker image's docs say.
        ([], {"PLYFORGE_NO_AUTO_UPDATE": "0"}, True),
        (["--auto-update"], {"PLYFORGE_NO_AUTO_UPDATE": "1"}, True),
    ],
)
def test_auto_update_is_turned_off_by_flag_or_environment(
    argv: list[str], environ: dict[str, str], auto_update: bool | None
) -> None:
    assert parser(environ).parse_args(argv).auto_update is auto_update
