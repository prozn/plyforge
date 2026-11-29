"""A Fixed-games test from creation to finish, played by a real worker loop.

The worker clones the stub engine over `file://`, builds both Revisions with the
real compiler and `make`, and plays through a fake fastchess that replays a
recorded `-events` stream.
"""

import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from http import HTTPStatus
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
    engine = await instance.client.post(
        "/api/v1/engines",
        json={"name": "Stub", "repo_url": stub_engine.url, "build_dir": "src"},
    )
    assert engine.status_code == HTTPStatus.CREATED, engine.text
    test = await instance.client.post(
        "/api/v1/tests",
        json={
            "engine": "stub",
            "dev_ref": "patch",
            "base_ref": "main",
            "tc": "10+0.1",
            "games": games,
        },
    )
    assert test.status_code == HTTPStatus.CREATED, test.text
    return test.json()["id"]


StartWorker = Callable[..., AbstractAsyncContextManager[Worker]]


@pytest.fixture
def start_worker(instance: Instance, tmp_path: Path) -> StartWorker:
    """Start a real worker loop against the instance, with the fake fastchess."""

    @asynccontextmanager
    async def start(token: str, threads: int) -> AsyncGenerator[Worker]:
        config = WorkerConfig(url=instance.url, token=token, worker_id=uuid.uuid4(), name="box-1")
        async with httpx.AsyncClient(transport=instance.transport, base_url=instance.url) as http:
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


async def new_token(instance: Instance) -> str:
    response = await instance.client.post("/api/v1/worker-tokens", json={"label": "lab"})
    return response.json()["token"]


async def test_a_worker_plays_a_fixed_games_test_to_the_finish(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await setup_engine_and_test(instance, stub_engine, games=12)
    token = await new_token(instance)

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
    token = await new_token(instance)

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
