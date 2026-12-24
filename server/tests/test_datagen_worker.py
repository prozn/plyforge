"""A real worker loop plays a Datagen run's Batches with the stub engine's own `datagen`.

With `--hold <dir>` among its arguments the stub engine stops partway through each Chunk
until the test lets it go on, so a test knows which Chunks are being played.
"""

import hashlib
import io
import os
import shlex
import uuid
from http import HTTPStatus
from typing import TYPE_CHECKING, Literal

import anyio
import httpx2
import pytest
from report_hook import ReportHook, lose, too_many_requests
from stub_engine import BUILD_ERROR, DATAGEN_ARGS, DATAGEN_COMMAND, DATAGEN_ERROR
from test_datagen_controls import act
from test_datagen_runs import RUNS, create_run, download
from test_networks import upload

from plyforge import chunks, viriformat
from plyforge.workers import LEASE
from plyforge_worker import datagen as worker_datagen
from plyforge_worker.instance import InstanceProblem

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker

WEIGHTS = b"weights"
WEIGHTS_SHA = hashlib.sha256(WEIGHTS).hexdigest()
# Far longer than anything here takes, even on a busy machine.
TIMEOUT = 30


@pytest.fixture
async def datagen(instance: Instance, stub_engine: StubEngineRepo) -> Instance:
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    response = await instance.client.patch(
        "/api/v1/engines/stub",
        json={"datagen_command": DATAGEN_COMMAND, "datagen_extra_args": DATAGEN_ARGS},
    )
    assert response.status_code == HTTPStatus.OK, response.text
    return instance


class Held:
    """The Chunks the stub engine is playing, held partway in `directory`."""

    def __init__(self, directory: Path) -> None:
        directory.mkdir()
        self._directory = directory

    @property
    def extra_args(self) -> str:
        return f"--hold {shlex.quote(str(self._directory))}"

    def seeds(self) -> set[int]:
        """The seed of each Chunk begun so far."""
        return {int(path.stem) for path in self._directory.glob("*.pid")}

    async def until_begun(self, count: int) -> set[int]:
        while len(self.seeds()) < count:  # noqa: ASYNC110  # other processes write them
            await anyio.sleep(0.01)
        return self.seeds()

    def release(self, seed: int) -> None:
        (self._directory / f"{seed}.go").touch()

    def playing(self) -> set[int]:
        """The seeds whose process is still there."""
        return {seed for seed in self.seeds() if _alive(self._pid(seed))}

    async def until_none_plays(self) -> None:
        """Waits for killed processes to be gone. One killed as it starts may outlast the
        call that killed it a moment; one that wasn't killed is held, so never goes."""
        with anyio.fail_after(TIMEOUT):
            while self.playing():  # noqa: ASYNC110  # other processes end
                await anyio.sleep(0.01)

    def _pid(self, seed: int) -> int:
        return int((self._directory / f"{seed}.pid").read_text())


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def held(tmp_path: Path) -> Held:
    return Held(tmp_path / "held")


async def new_token(instance: Instance) -> str:
    return (await instance.new_worker_token())["token"]


async def run_now(instance: Instance, run: dict) -> dict:
    return (await instance.client.get(f"{RUNS}/{run['id']}")).json()


async def blocks(instance: Instance, run: dict) -> list[dict]:
    return (await run_now(instance, run))["blocks"]


def leftovers(tmp_path: Path) -> list[Path]:
    """What the worker's home holds of the Batches it played."""
    return list((tmp_path / "worker").glob("games"))


async def test_a_worker_builds_with_the_network_and_plays_a_run_to_its_target(
    datagen: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    # Its make fails unless EVALFILE is the Network.
    stub_engine.commit(bench=7, message="Checks its Network", branch="net", network=WEIGHTS)
    await upload(datagen.client, WEIGHTS, name="Main")
    run = await create_run(
        datagen.client, ref="net", network=WEIGHTS_SHA, games_per_chunk=5, target_positions=1000
    )

    async with start_worker(await new_token(datagen), threads=2) as worker:
        assert await worker.work_once() is None

    after = await run_now(datagen, run)
    assert (after["state"], after["blocks"]) == ("finished", [])
    assert after["positions"] >= 1000
    counts = viriformat.count(io.BytesIO((await download(datagen, run)).content))
    assert (counts.games, counts.positions) == (after["games"], after["positions"])
    assert leftovers(tmp_path) == []


async def pause(datagen: Instance, run: dict) -> None:
    await act(datagen.client, run, "pause")


async def lose_leases(datagen: Instance, _run: dict) -> None:
    datagen.clock.advance(LEASE)


@pytest.mark.parametrize("stop", [pause, lose_leases])
async def test_threads_play_at_once_and_upload_as_they_finish_until_stopped(
    *,
    datagen: Instance,
    start_worker: StartWorker,
    held: Held,
    tmp_path: Path,
    stop: Callable,
) -> None:
    run = await create_run(datagen.client, games_per_chunk=2, extra_args=held.extra_args)
    # The lowest free Chunks go out first, so one of the two begun first is Chunk 0.
    first = chunks.seed(run["id"], 0)
    uploads = ReportHook(datagen.transport, lambda _n, _request: None, call="chunks/0")

    async with start_worker(await new_token(datagen), threads=2, transport=uploads) as worker:
        # Often enough to hear soon that the run stopped.
        worker.report_interval = 0.05
        with anyio.fail_after(TIMEOUT):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(worker.work_once)
                begun = await held.until_begun(2)
                assert held.playing() == begun
                assert first in begun
                held.release(first)
                await uploads.delivery_after(0)
                # Its thread goes on to another Chunk while the other thread's is held.
                await held.until_begun(3)
                partway = await run_now(datagen, run)
                assert len(held.playing()) == 2
                await stop(datagen, run)

    assert (partway["state"], partway["chunks"], partway["games"]) == ("running", 1, 2)
    await held.until_none_plays()
    assert len(held.seeds()) == 3
    assert (await run_now(datagen, run))["chunks"] == 1
    assert leftovers(tmp_path) == []


async def test_chunks_being_played_when_the_target_is_reached_are_finished(
    datagen: Instance, start_worker: StartWorker, held: Held, tmp_path: Path
) -> None:
    run = await create_run(
        datagen.client, games_per_chunk=2, target_positions=1, extra_args=held.extra_args
    )
    first, second = (chunks.seed(run["id"], index) for index in range(2))
    uploads = ReportHook(datagen.transport, lambda _n, _request: None, call="chunks/0")
    reports = ReportHook(uploads, lambda _n, _request: None)

    async with start_worker(await new_token(datagen), threads=2, transport=reports) as worker:
        # Often enough to hear soon that the run stopped.
        worker.report_interval = 0.05
        with anyio.fail_after(TIMEOUT):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(worker.work_once)
                await held.until_begun(2)
                held.release(first)
                await uploads.delivery_after(0)
                # By the second report from here, the worker has acted on the first's reply.
                await reports.delivery_after(len(reports.bodies) + 1)
                reached = await run_now(datagen, run)
                assert held.playing() == {second}
                held.release(second)

    assert (reached["state"], reached["chunks"]) == ("finished", 1)
    assert (await run_now(datagen, run))["chunks"] == 2
    # Neither thread began another.
    assert held.seeds() == {first, second}
    assert leftovers(tmp_path) == []


async def test_a_worker_shutting_down_kills_its_chunks(
    datagen: Instance, start_worker: StartWorker, held: Held, tmp_path: Path
) -> None:
    run = await create_run(datagen.client, extra_args=held.extra_args)

    async with start_worker(await new_token(datagen), threads=2) as worker:
        with anyio.fail_after(TIMEOUT):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(worker.work_once)
                await held.until_begun(2)
                tasks.cancel_scope.cancel()

    await held.until_none_plays()
    assert (await run_now(datagen, run))["chunks"] == 0
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize(
    ("breaks", "reason", "detail", "log"),
    [
        ("build", "build_failed", "make", BUILD_ERROR),
        ("bench", "bench_failed", "bench exited with 1", ""),
        ("datagen", "datagen_failed", "exited with 1", DATAGEN_ERROR),
        ("datagen file", "datagen_failed", "wrote no file", ""),
    ],
)
async def test_a_failing_engine_blocks_the_worker_from_the_run(  # noqa: PLR0913  # fixtures and case
    *,
    datagen: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    tmp_path: Path,
    breaks: Literal["build", "bench", "datagen", "datagen file"],
    reason: str,
    detail: str,
    log: str,
) -> None:
    stub_engine.commit(bench=8, message="Broken", branch="broken", breaks=breaks)
    run = await create_run(datagen.client, ref="broken")
    worker_id = uuid.uuid4()

    async with start_worker(await new_token(datagen), threads=2, worker_id=worker_id) as worker:
        assert await worker.work_once() is None
        # Offered nothing more, it waits.
        assert await worker.work_once() is not None

    after = await run_now(datagen, run)
    (block,) = after["blocks"]
    assert (block["worker"], block["worker_id"]) == ("box-1", str(worker_id))
    assert block["reason"] == reason
    assert detail in block["detail"]
    printed = await datagen.client.get(f"{RUNS}/{run['id']}/workers/{worker_id}/log")
    assert log in printed.json()["log"]
    assert after["chunks"] == 0
    assert leftovers(tmp_path) == []


async def test_a_bench_mismatch_blocks_the_worker_before_any_chunk_runs(
    datagen: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, held: Held
) -> None:
    stub_engine.commit(bench=9, message="Nine", branch="nine")
    run = await create_run(datagen.client, ref="nine", bench=42, extra_args=held.extra_args)

    async with start_worker(await new_token(datagen), threads=2) as worker:
        with anyio.fail_after(TIMEOUT):
            assert await worker.work_once() is None
            assert await worker.work_once() is not None

    (block,) = await blocks(datagen, run)
    assert (block["reason"], block["expected"]) == ("bench_mismatch", 42)
    assert block["reported"] == [9, 9]
    assert held.seeds() == set()


async def test_a_network_the_instance_lost_blocks_the_worker(
    datagen: Instance, start_worker: StartWorker
) -> None:
    await upload(datagen.client, WEIGHTS, name="Main")
    run = await create_run(datagen.client, network=WEIGHTS_SHA)
    (file,) = [path for path in datagen.networks_dir.rglob("*") if path.is_file()]
    file.unlink()

    async with start_worker(await new_token(datagen), threads=1) as worker:
        assert await worker.work_once() is None

    (block,) = await blocks(datagen, run)
    assert (block["reason"], block["file"]) == ("file_failed", WEIGHTS_SHA)


async def test_a_stop_during_the_network_download_ends_the_batch_quietly(
    datagen: Instance, start_worker: StartWorker
) -> None:
    await upload(datagen.client, WEIGHTS, name="Main")
    run = await create_run(datagen.client, network=WEIGHTS_SHA)
    # The instance stays too busy to send the file, so the worker keeps trying.
    asked = anyio.Event()

    def refuse(_n: int, _request: httpx2.Request) -> httpx2.Response:
        asked.set()
        return too_many_requests()

    busy = ReportHook(datagen.transport, refuse, call=WEIGHTS_SHA)

    async with start_worker(await new_token(datagen), threads=1, transport=busy) as worker:
        # Often enough to hear soon that the run stopped.
        worker.report_interval = 0.05
        with anyio.fail_after(TIMEOUT):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(worker.work_once)
                await asked.wait()
                await pause(datagen, run)

    assert await blocks(datagen, run) == []


async def test_a_lost_upload_is_retried(datagen: Instance, start_worker: StartWorker) -> None:
    run = await create_run(datagen.client, games_per_chunk=5, target_positions=1)

    def lose_twice(n: int, request: httpx2.Request) -> None:
        if n <= 2:
            lose(request)

    hook = ReportHook(datagen.transport, lose_twice, call="chunks/0")

    async with start_worker(await new_token(datagen), threads=1, transport=hook) as worker:
        assert await worker.work_once() is None

    assert hook.reports == 3
    after = await run_now(datagen, run)
    assert (after["state"], after["chunks"]) == ("finished", 1)


async def test_a_chunk_that_cannot_be_uploaded_for_long_is_dropped(
    datagen: Instance, start_worker: StartWorker, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(worker_datagen, "UPLOAD_SECONDS", 0)
    run = await create_run(datagen.client, games_per_chunk=5, target_positions=1)
    hook = ReportHook(datagen.transport, lambda _n, request: lose(request), call="chunks/0")

    async with start_worker(await new_token(datagen), threads=1, transport=hook) as worker:
        assert await worker.work_once() is None

    # It played on after dropping Chunk 0, which someone would have to play again.
    assert hook.reports == 1
    after = await run_now(datagen, run)
    assert (after["state"], after["chunks"]) == ("finished", 1)
    assert leftovers(tmp_path) == []


async def test_a_chunk_the_instance_refuses_ends_the_batch(
    datagen: Instance, start_worker: StartWorker, tmp_path: Path
) -> None:
    """The worker rests before it asks again, as after any refused call, rather than play
    the same Chunk over and over."""
    await create_run(datagen.client, games_per_chunk=5)
    refusal = httpx2.Response(
        422, json={"type": "chunk-invalid", "title": "Refused", "status": 422, "detail": "Torn."}
    )
    refuse = ReportHook(datagen.transport, lambda _n, _request: refusal, call="chunks/0")

    async with start_worker(await new_token(datagen), threads=2, transport=refuse) as worker:
        with pytest.raises(InstanceProblem, match="Torn"):
            await worker.work_once()

    assert leftovers(tmp_path) == []
