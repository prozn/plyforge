"""A Fixed-games test from creation to finish, played by a real worker loop.

The worker clones the stub engine over `file://`, builds both Revisions with the
real compiler and `make`, and plays through a fake fastchess that replays a
recorded `-events` stream.
"""

import logging
from typing import TYPE_CHECKING

import pytest
from fake_fastchess import SIX_PAIRS_PGN, Staging
from report_hook import ReportHook
from test_openings import EPD_SHA, book_test

from plyforge_worker.games import GamesError

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker


async def test_a_worker_plays_a_fixed_games_test_to_the_finish(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]
    caplog.set_level(logging.INFO, logger="plyforge_worker.worker")

    async with start_worker(token, threads=2) as worker:
        assert await worker.work_once() is None  # played a Batch
        retry_after = await worker.work_once()

    assert retry_after is not None
    assert retry_after > 0
    # The worker's clock ticks a second at each read: fastchess starting, then the
    # recording's 24 game events, then its end. Its games take 34 seconds in all.
    (played,) = [r.getMessage() for r in caplog.records if r.getMessage().endswith("idle")]
    assert played.endswith(": played the Batch in 25.0s on 2 slots, 34.0s of games: 32.0% idle")
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert test["finished_at"] is not None
    # fastchess's own summary of the recorded run: W 3, L 0, D 9, Ptnml [0, 0, 4, 1, 1].
    assert test["results"] == {
        "games": 12,
        "wins": 3,
        "losses": 0,
        "draws": 9,
        "pentanomial": [0, 0, 4, 1, 1],
    }
    # Fishtest's get_elo and pentanomial nElo on the same counts.
    assert test["stats"] == {
        "pairs": 6,
        "elo": {
            "value": pytest.approx(88.616, abs=1e-3),
            "error": pytest.approx(118.566, abs=1e-3),
        },
        "los": pytest.approx(0.945203, abs=1e-6),
        "nelo": {
            "value": pytest.approx(160.449, abs=1e-3),
            "error": pytest.approx(131.560, abs=1e-3),
        },
        "sprt": None,
    }


async def test_fastchess_leaves_nothing_where_the_worker_was_started(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """fastchess autosaves its `config.json` into its working directory, so it plays in
    one of the worker's own. The worker's home is relative, as `--home` can be, so the
    paths fastchess is given, to the engines, the Book and the PGN it writes, must
    still find them from there."""
    started_from = tmp_path / "started-from"
    started_from.mkdir()
    monkeypatch.chdir(started_from)
    test_id = await book_test(instance, stub_engine, EPD_SHA, games=12, save_pgns=True)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=2, stream=SIX_PAIRS_PGN, relative_home=True) as worker:
        assert await worker.work_once() is None  # played a Batch

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"  # its one Batch played in full
    assert test["pgns"]["games"] == test["results"]["games"]
    assert list(started_from.iterdir()) == []


async def test_a_batch_clears_what_fastchess_left_from_a_killed_worker(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    """A worker killed mid-Batch never removes fastchess's directory, so the next Batch
    clears every one it finds: a worker plays one Batch at a time."""
    left = tmp_path / "worker" / "games" / "7"
    left.mkdir(parents=True)
    (left / "config.json").write_text("{}")
    await instance.create_stub_test(stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=2) as worker:
        assert await worker.work_once() is None  # played a Batch

    assert not (tmp_path / "worker" / "games").exists()


async def test_fastchess_failing_leaves_none_of_its_files(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    await instance.create_stub_test(stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=2, staging=Staging(exit_after=3)) as worker:
        with pytest.raises(GamesError):
            await worker.work_once()

    assert not (tmp_path / "worker" / "games").exists()


async def test_a_new_test_is_pending_with_no_results(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12)

    before = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()

    assert before["state"] == "pending"
    assert before["results"]["games"] == 0
    assert before["stats"] is None


async def test_the_worker_reports_mid_batch_counting_only_finished_pairs(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
) -> None:
    await instance.create_stub_test(stub_engine, games=8)
    token = (await instance.new_worker_token())["token"]
    hook = ReportHook(instance.transport, lambda _n, _request: None)
    # The recording finishes game 2, game 3, then game 1: round 1 is a pair, and
    # round 2 has one game played while fastchess pauses.
    staging = Staging(pause_after=3, pause_seconds=1.0)

    async with start_worker(token, threads=1, transport=hook, staging=staging) as worker:
        worker.report_interval = 0.05
        await worker.work_once()

    paused = [r for r in hook.delivered if r["finished"] == "0"]
    assert paused, "no report while fastchess paused mid-Batch"
    # Dev won both games of pair 0; round 2's lone game isn't counted yet.
    assert {(r["wins"], r["losses"], r["draws"]) for r in paused} == {(2, 0, 0)}
    assert hook.delivered[-1]["finished"] == "0-3"


async def test_pairs_finished_before_fastchess_fails_are_still_reported(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=8)
    token = (await instance.new_worker_token())["token"]
    # The recording finishes games 2, 3, 1, 5, 6, 4: after six, rounds 1-3 are pairs
    # (WW, DD, WD) and fastchess fails before round 4 finishes.
    staging = Staging(exit_after=6)

    async with start_worker(token, threads=1, staging=staging) as worker:
        with pytest.raises(GamesError):
            await worker.work_once()

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"
    assert test["results"]["pentanomial"] == [0, 0, 1, 1, 1]
