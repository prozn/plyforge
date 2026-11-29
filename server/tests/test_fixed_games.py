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
from fake_fastchess import fake_fastchess

from plyforge_worker.config import WorkerConfig
from plyforge_worker.worker import Worker

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance


async def setup_engine_and_test(instance: Instance, stub_engine: StubEngineRepo, games: int) -> int:
    """Register the stub engine and create a Fixed-games test; returns its ID."""
    await instance.create_first_admin()
    stub_engine.commit(bench=7654321, message="Faster search", branch="patch")
    await instance.register_engine(stub_engine.url)
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=games)
    return test["id"]


class ReportHook(httpx.AsyncBaseTransport):
    """Passes calls to the instance, running `before` ahead of each report until it
    returns False."""

    def __init__(self, inner: httpx.AsyncBaseTransport, before: Callable[[], bool]) -> None:
        self._inner = inner
        self._before = before
        self.reports = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/report"):
            self.reports += 1
            if self._before():
                raise httpx.ConnectError("the instance is down", request=request)
        return await self._inner.handle_async_request(request)


StartWorker = Callable[..., AbstractAsyncContextManager[Worker]]


@pytest.fixture
def start_worker(instance: Instance, tmp_path: Path) -> StartWorker:
    """Start a real worker loop against the instance, with the fake fastchess."""

    @asynccontextmanager
    async def start(
        token: str, threads: int, transport: httpx.AsyncBaseTransport | None = None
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
                fastchess=fake_fastchess(tmp_path),
            )
            await worker.hello()
            yield worker

    return start


async def test_a_worker_plays_a_fixed_games_test_to_the_finish(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await setup_engine_and_test(instance, stub_engine, games=12)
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


async def test_the_worker_plays_only_the_pairs_it_was_given(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await setup_engine_and_test(instance, stub_engine, games=8)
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
    test_id = await setup_engine_and_test(instance, stub_engine, games=12)

    before = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()

    assert before["state"] == "pending"
    assert before["results"]["games"] == 0


async def test_the_worker_retries_a_report_until_the_instance_answers(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await setup_engine_and_test(instance, stub_engine, games=8)
    token = (await instance.new_worker_token())["token"]
    failures = iter(range(3))
    flaky = ReportHook(instance.transport, lambda: next(failures, None) is not None)

    async with start_worker(token, threads=1, transport=flaky) as worker:
        await worker.work_once()

    assert flaky.reports == 4  # noqa: PLR2004  # three lost, then the one that got through
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert test["results"]["games"] == 8  # noqa: PLR2004  # counted once


async def test_a_worker_whose_lease_ran_out_drops_the_batch_and_its_pairs_are_replayed(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await setup_engine_and_test(instance, stub_engine, games=8)
    token = (await instance.new_worker_token())["token"]

    def stall_once() -> bool:
        if hook.reports == 1:  # the first report reaches the instance after the lease
            instance.clock.advance(timedelta(minutes=6))
        return False

    hook = ReportHook(instance.transport, stall_once)
    async with start_worker(token, threads=1, transport=hook) as worker:
        assert await worker.work_once() is None
        dropped = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
        assert await worker.work_once() is None  # the same pairs, reissued

    assert dropped["results"]["games"] == 0
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert test["results"]["games"] == 8  # noqa: PLR2004  # the reissued pairs, once
