"""A Fixed-games test from creation to finish, played by a real worker loop.

The worker clones the stub engine over `file://`, builds both Revisions with the
real compiler and `make`, and plays through a fake fastchess that replays a
recorded `-events` stream.
"""

import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import timedelta
from typing import TYPE_CHECKING

import httpx
import pytest
from fake_fastchess import Staging, fake_fastchess
from report_hook import ReportHook, lose, too_many_requests

from plyforge_worker import worker as worker_loop
from plyforge_worker.config import WorkerConfig
from plyforge_worker.games import GamesError
from plyforge_worker.worker import Worker

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance


StartWorker = Callable[..., AbstractAsyncContextManager[Worker]]


@pytest.fixture
def start_worker(instance: Instance, tmp_path: Path) -> StartWorker:
    """Start a real worker loop against the instance, with the fake fastchess."""

    @asynccontextmanager
    async def start(
        token: str,
        threads: int,
        transport: httpx.AsyncBaseTransport | None = None,
        staging: Staging | None = None,
    ) -> AsyncGenerator[Worker]:
        config = WorkerConfig(url=instance.url, token=token, worker_id=uuid.uuid4(), name="box-1")
        async with httpx.AsyncClient(
            transport=transport or instance.transport, base_url=instance.url
        ) as http:
            worker = Worker(
                config,
                http=http,
                home=tmp_path / "worker",
                threads=threads,
                fastchess=fake_fastchess(tmp_path, staging=staging),
            )
            await worker.hello()
            yield worker

    return start


async def test_a_worker_plays_a_fixed_games_test_to_the_finish(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=2) as worker:
        assert await worker.work_once() is None  # played a Batch
        retry_after = await worker.work_once()

    assert retry_after is not None
    assert retry_after > 0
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
    }


async def test_the_worker_plays_only_the_pairs_it_was_given(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=8)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=1) as worker:
        await worker.work_once()

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    # The recording's first four rounds: WW, DD, WD, DD.
    assert test["results"] == {
        "games": 8,
        "wins": 3,
        "losses": 0,
        "draws": 5,
        "pentanomial": [0, 0, 2, 1, 1],
    }


async def test_a_new_test_is_pending_with_no_results(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12)

    before = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()

    assert before["state"] == "pending"
    assert before["results"]["games"] == 0
    assert before["stats"] is None


async def test_the_worker_retries_a_report_until_the_instance_answers(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    games, lost = 8, 3
    test_id = await instance.create_stub_test(stub_engine, games=games)
    token = (await instance.new_worker_token())["token"]

    def lose_the_first(n: int, request: httpx.Request) -> None:
        if n <= lost:
            lose(request)

    flaky = ReportHook(instance.transport, lose_the_first)
    async with start_worker(token, threads=1, transport=flaky) as worker:
        await worker.work_once()

    assert flaky.reports == lost + 1
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert test["results"]["games"] == games  # counted once


async def test_a_worker_whose_lease_ran_out_drops_the_batch_and_its_pairs_are_replayed(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    games = 8
    test_id = await instance.create_stub_test(stub_engine, games=games)
    token = (await instance.new_worker_token())["token"]

    def stall_the_first(n: int, _: httpx.Request) -> None:
        if n == 1:  # the first report reaches the instance after the lease ran out
            instance.clock.advance(timedelta(minutes=6))

    hook = ReportHook(instance.transport, stall_the_first)
    async with start_worker(token, threads=1, transport=hook) as worker:
        assert await worker.work_once() is None
        dropped = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
        assert await worker.work_once() is None  # the same pairs, reissued

    assert dropped["results"]["games"] == 0
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert test["results"]["games"] == games  # the reissued pairs, once


async def test_the_worker_reports_mid_batch_counting_only_finished_pairs(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await instance.create_stub_test(stub_engine, games=8)
    token = (await instance.new_worker_token())["token"]
    monkeypatch.setattr(worker_loop, "REPORT_INTERVAL", 0.05)
    hook = ReportHook(instance.transport, lambda _n, _request: None)
    # The recording finishes game 2, game 3, then game 1: round 1 is a pair, and
    # round 2 has one game played while fastchess pauses.
    staging = Staging(pause_after=3, pause_seconds=1.0)

    async with start_worker(token, threads=1, transport=hook, staging=staging) as worker:
        await worker.work_once()

    paused = [r for r in hook.delivered if r["finished"] == "0"]
    assert paused, "no report while fastchess paused mid-Batch"
    # Dev won both games of pair 0; round 2's lone game isn't counted yet.
    assert {(r["wins"], r["losses"], r["draws"]) for r in paused} == {(2, 0, 0)}
    assert hook.delivered[-1]["finished"] == "0-3"


async def test_a_worker_asked_to_slow_down_keeps_reporting(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    games = 8
    test_id = await instance.create_stub_test(stub_engine, games=games)
    token = (await instance.new_worker_token())["token"]
    monkeypatch.setattr(worker_loop, "REPORT_INTERVAL", 0.05)
    hook = ReportHook(instance.transport, lambda n, _: too_many_requests() if n == 1 else None)
    staging = Staging(pause_after=1, pause_seconds=0.5)

    async with start_worker(token, threads=1, transport=hook, staging=staging) as worker:
        assert await worker.work_once() is None

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert test["results"]["games"] == games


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
