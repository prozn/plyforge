"""The worker's CPU options, given as flags or as `PLYFORGE_*` environment variables."""

import pytest

from plyforge_worker.cli import cpu_request, parser
from plyforge_worker.cpus import Cores, CpuRequest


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
