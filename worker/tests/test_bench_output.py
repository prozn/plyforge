"""Reading the node count and speed from the `bench` output of real engines."""

import sys
from pathlib import Path

import anyio
import pytest

from plyforge_protocol import BenchResult
from plyforge_worker.bench import BenchError, bench_every_slot, parse_bench

STOCKFISH = """\
Position: 50/50 (8/8/8/8/8/8/8/8 w - - 0 1)
info string NNUE evaluation using nn-1111cefa1111.nnue enabled
bestmove a2a3

===========================
Total time (ms) : 2051
Nodes searched  : 2030154
Nodes/second    : 989836
"""
ETHEREAL = """\
Bench [# 49]           12 cp  Best:    e2e4  Nodes:     91411
Bench [# 50]          -29 cp  Best:    b1c3  Nodes:     83420
OVERALL: 4120000 nodes 1650213 nps
"""


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        pytest.param(STOCKFISH, (2030154, 989836), id="stockfish"),
        pytest.param(ETHEREAL, (4120000, 1650213), id="ethereal"),
    ],
)
def test_the_totals_come_from_the_last_lines_that_give_them(
    output: str, expected: tuple[int, int]
) -> None:
    assert parse_bench(output) == expected


def test_output_without_totals_is_an_error() -> None:
    with pytest.raises(BenchError):
        parse_bench("uciok\nreadyok\n")


def test_a_speed_of_zero_is_an_error() -> None:
    with pytest.raises(BenchError):
        parse_bench("OVERALL: 4120000 nodes 0 nps\n")


def test_a_node_count_too_large_to_report_is_an_error() -> None:
    with pytest.raises(BenchError):
        parse_bench(f"OVERALL: {2**31} nodes 1000000 nps\n")


# An engine that only benches, as a shell script, or a batch file on Windows.
ENGINE_SCRIPT = {
    False: "#!/bin/sh\necho 'OVERALL: 4120000 nodes 1650213 nps'\n",
    True: "@echo OVERALL: 4120000 nodes 1650213 nps\r\n",
}


def test_a_bench_runs_a_binary_given_by_a_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker home such as `.dev/worker` gives relative binary paths, and each bench
    runs in its binary's own directory."""
    name = "engine.cmd" if sys.platform == "win32" else "engine"
    engine = tmp_path / "builds" / name
    engine.parent.mkdir()
    engine.write_text(ENGINE_SCRIPT[sys.platform == "win32"])
    engine.chmod(0o755)
    monkeypatch.chdir(tmp_path)

    result = anyio.run(bench_every_slot, Path("builds") / name, 2)

    assert result == BenchResult(nodes=[4120000] * 2, nps=[1650213.0] * 2)
