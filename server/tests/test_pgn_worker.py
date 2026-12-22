"""A real worker loop saving PGNs: what it uploads, and that uploads never hold it up.

fastchess is the fake replaying `six-pairs-pgn`, a real run recorded with `-pgnout`,
which writes the recorded games to the worker's PGN file as their events go out.
"""

import gzip
import json
import uuid
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2
import pytest
from fake_fastchess import SIX_PAIRS_PGN, Staging, recorded_args
from report_hook import ReportHook, lose

from plyforge_protocol.pgn import game_ids
from plyforge_worker.games import GamesError

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker


async def test_the_worker_uploads_only_the_games_of_the_pairs_it_reported(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12, save_pgns=True)
    token = (await instance.new_worker_token())["token"]
    hook = ReportHook(instance.transport, lambda _n, _request: None, call="pgn")
    # Games 1-9 finish, out of the twelve: rounds 1-4 are pairs, round 5 has one game.
    staging = Staging(exit_after=9)

    async with start_worker(
        token, threads=2, transport=hook, staging=staging, stream=SIX_PAIRS_PGN
    ) as worker:
        with pytest.raises(GamesError):
            await worker.work_once()

    assert "-pgnout" in recorded_args(tmp_path)
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["results"]["games"] == 8  # noqa: PLR2004  # four whole pairs
    [upload] = hook.bodies
    assert game_ids(gzip.decompress(upload).decode()) == [1, 2, 3, 4, 5, 6, 7, 8]
    download = await instance.client.get(f"/api/v1/tests/{test_id}/pgn.gz")
    assert download.status_code == HTTPStatus.OK
    assert download.content == upload
    assert test["pgns"] == {"games": 8, "bytes": len(upload), "deleted": False}


async def test_a_lost_upload_is_retried_in_the_background_while_the_next_batch_plays(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    first = await instance.create_stub_test(stub_engine, games=12, save_pgns=True)
    second = (await instance.create_test("stub", dev_ref="patch", base_ref="main", save_pgns=True))[
        "id"
    ]
    token = (await instance.new_worker_token())["token"]
    held = True
    attempted: set[str] = set()
    attempt = anyio.Event()

    def lose_while_held(_n: int, request: httpx2.Request) -> None:
        if held:
            attempted.add(request.url.path)
            attempt.set()
            lose(request)

    hook = ReportHook(instance.transport, lose_while_held, call="pgn")

    async with start_worker(token, threads=2, transport=hook, stream=SIX_PAIRS_PGN) as worker:
        assert await worker.work_once() is None
        with anyio.fail_after(10):
            await attempt.wait()
        assert await worker.work_once() is None
        attempt = anyio.Event()
        tests = [(await instance.client.get(f"/api/v1/tests/{t}")).json() for t in (first, second)]
        # Both Batches played and reported while the first upload was still being lost.
        assert [test["state"] for test in tests] == ["finished", "finished"]
        assert hook.bodies == []
        with anyio.fail_after(10):
            await attempt.wait()
        # Only the first Batch retries. The second waits on disk for its turn.
        assert len(attempted) == 1
        held = False

    assert len(hook.bodies) == 2  # noqa: PLR2004  # one per Batch, once let through
    for test_id in (first, second):
        test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
        assert test["pgns"]["games"] == 12  # noqa: PLR2004  # six whole pairs


async def test_a_restart_resumes_an_interrupted_upload_without_playing_another_batch(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id = await instance.create_stub_test(stub_engine, games=12, save_pgns=True)
    token = (await instance.new_worker_token())["token"]
    worker_id = uuid.uuid4()
    attempts: list[bytes] = []

    def interrupt_first_upload(n: int, request: httpx2.Request) -> None:
        attempts.append(request.content)
        if n == 1:
            stop.cancel()
            lose(request)

    hook = ReportHook(instance.transport, interrupt_first_upload, call="pgn")
    with anyio.fail_after(10), anyio.CancelScope() as stop:
        async with start_worker(
            token, threads=2, worker_id=worker_id, transport=hook, stream=SIX_PAIRS_PGN
        ) as worker:
            assert await worker.work_once() is None
            await anyio.sleep_forever()  # the first upload stops the worker

    async with start_worker(token, threads=2, worker_id=worker_id, transport=hook):
        pass
    [upload] = hook.bodies
    assert attempts == [upload, upload]
    download = await instance.client.get(f"/api/v1/tests/{test_id}/pgn.gz")
    assert download.content == upload

    # A subsequent restart must not replay the successful upload.
    async with start_worker(token, threads=2, worker_id=worker_id, transport=hook):
        pass
    assert attempts == [upload, upload]


class PausingTransport(httpx2.AsyncBaseTransport):
    """Pauses the test just before the first report finishing pairs 0 and 1 reaches it,
    as its author might while the Batch plays. Keeps every report's reply status and
    every PGN upload."""

    def __init__(self, instance: Instance, test_id: int) -> None:
        self._instance = instance
        self._test_id = test_id
        self.paused = False
        self.reports: list[str] = []
        self.uploads: list[bytes] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        reporting = path.endswith("/report")
        if reporting and not self.paused and json.loads(request.content)["finished"] == "0-1":
            self.paused = True
            paused = await self._instance.client.post(f"/api/v1/tests/{self._test_id}/pause")
            assert paused.is_success, paused.text
        if path.endswith("/pgn"):
            self.uploads.append(request.content)
        response = await self._instance.transport.handle_async_request(request)
        if reporting:
            await response.aread()
            reply = response.json()
            self.reports.append(reply.get("type") or reply["action"])
        return response


async def test_a_batch_cut_short_by_a_pause_uploads_the_pairs_it_reported_before(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    """The final report is refused once the pause ends the lease, but the pairs an
    earlier report finished count, and so do their games."""
    test_id = await instance.create_stub_test(stub_engine, games=12, save_pgns=True)
    token = (await instance.new_worker_token())["token"]
    transport = PausingTransport(instance, test_id)
    # Rounds 1 and 2 have finished after game 4. The pause is many report intervals
    # long, so a report of pairs 0 and 1 goes out during it.
    staging = Staging(pause_after=4, pause_seconds=1.0)

    async with start_worker(
        token, threads=2, transport=transport, staging=staging, stream=SIX_PAIRS_PGN
    ) as worker:
        worker.report_interval = 0.05
        assert await worker.work_once() is None

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    [upload] = transport.uploads
    assert test["state"] == "paused"
    assert transport.reports[-1] == "lease-expired"
    assert test["results"]["games"] == 4  # noqa: PLR2004  # pairs 0 and 1
    assert game_ids(gzip.decompress(upload).decode()) == [1, 2, 3, 4]
    assert test["pgns"]["games"] == 4  # noqa: PLR2004  # pairs 0 and 1


async def test_a_batch_longer_than_the_recording_uploads_every_game_once(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    """The fake fastchess repeats the recording with renumbered games, `GameId`s too."""
    test_id = await instance.create_stub_test(stub_engine, games=24, save_pgns=True)
    token = (await instance.new_worker_token())["token"]
    hook = ReportHook(instance.transport, lambda _n, _request: None, call="pgn")

    async with start_worker(token, threads=2, transport=hook, stream=SIX_PAIRS_PGN) as worker:
        assert await worker.work_once() is None

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    [upload] = hook.bodies
    assert test["results"]["games"] == 24  # noqa: PLR2004  # the whole test, one Batch
    assert sorted(game_ids(gzip.decompress(upload).decode())) == list(range(1, 25))


def upgrade_required() -> httpx2.Response:
    """The instance refusing the worker's protocol version."""
    status = HTTPStatus.UPGRADE_REQUIRED
    body = {"type": "upgrade-required", "title": status.phrase, "status": status}
    return httpx2.Response(status, json=body)


async def test_an_upload_refused_for_the_protocol_waits_for_the_upgraded_worker(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    """The worker keeps the PGN on disk, and once upgraded, here restarted, it uploads it."""
    test_id = await instance.create_stub_test(stub_engine, games=12, save_pgns=True)
    token = (await instance.new_worker_token())["token"]
    worker_id = uuid.uuid4()
    refused = ReportHook(instance.transport, lambda _n, _request: upgrade_required(), call="pgn")

    async with start_worker(
        token, threads=2, worker_id=worker_id, transport=refused, stream=SIX_PAIRS_PGN
    ) as worker:
        assert await worker.work_once() is None
    assert refused.reports == 1  # tried once, then left it for the upgrade
    let_through = ReportHook(instance.transport, lambda _n, _request: None, call="pgn")
    async with start_worker(token, threads=2, worker_id=worker_id, transport=let_through):
        pass

    [upload] = let_through.bodies
    download = await instance.client.get(f"/api/v1/tests/{test_id}/pgn.gz")
    assert download.content == upload


class HeldUpload(httpx2.AsyncBaseTransport):
    """Holds the first PGN upload on its way until `let_go` is set, then answers it with
    `answer`, or passes it on without one. Keeps every upload's path."""

    def __init__(self, inner: httpx2.AsyncBaseTransport, answer: httpx2.Response | None) -> None:
        self._inner = inner
        self._answer = answer
        self.held = anyio.Event()
        self.let_go = anyio.Event()
        self.uploads: list[str] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/pgn"):
            self.uploads.append(request.url.path)
            if not self.held.is_set():
                self.held.set()
                await self.let_go.wait()
                if self._answer is not None:
                    return self._answer
        return await self._inner.handle_async_request(request)


async def _two_tests_saving_pgns(instance: Instance, stub_engine: StubEngineRepo) -> list[int]:
    """The IDs of two tests of one Batch each."""
    first = await instance.create_stub_test(stub_engine, games=12, save_pgns=True)
    second = await instance.create_test("stub", dev_ref="patch", base_ref="main", save_pgns=True)
    return [first, second["id"]]


async def _saved_games(instance: Instance, test_ids: list[int]) -> list[int]:
    """How many games the instance holds PGNs of, for each test."""
    tests = [(await instance.client.get(f"/api/v1/tests/{t}")).json() for t in test_ids]
    return [test["pgns"]["games"] for test in tests]


async def test_a_pgn_handed_over_as_the_uploader_gives_up_is_uploaded_without_another_batch(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    """The uploader stops at an upload refused for the protocol. A PGN handed over during
    that upload still wakes it, and it sends both."""
    test_ids = await _two_tests_saving_pgns(instance, stub_engine)
    token = (await instance.new_worker_token())["token"]
    transport = HeldUpload(instance.transport, upgrade_required())

    async with start_worker(token, threads=2, transport=transport, stream=SIX_PAIRS_PGN) as worker:
        with anyio.fail_after(30):
            assert await worker.work_once() is None
            await transport.held.wait()
            assert await worker.work_once() is None
        transport.let_go.set()

    refused, *sent = transport.uploads
    assert len(sent) == 2  # noqa: PLR2004  # one per Batch
    assert sent[0] == refused != sent[1]
    assert await _saved_games(instance, test_ids) == [12, 12]


async def test_two_lanes_handing_over_pgns_at_once_upload_each_once(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    """Even with no background uploader, when each Lane would upload for itself."""
    test_ids = await _two_tests_saving_pgns(instance, stub_engine)
    token = (await instance.new_worker_token())["token"]
    transport = HeldUpload(instance.transport, None)

    async with start_worker(
        token, threads=2, transport=transport, stream=SIX_PAIRS_PGN, uploading=False
    ) as worker:

        async def play_on_a_lane() -> None:
            assert await worker.work_once() is None
            # The other Lane, uploading, is held until this one has handed its PGN over.
            transport.let_go.set()

        with anyio.fail_after(30):
            async with anyio.create_task_group() as lanes:
                lanes.start_soon(play_on_a_lane)
                lanes.start_soon(play_on_a_lane)

    assert len(transport.uploads) == 2  # noqa: PLR2004  # one per Batch
    assert len(set(transport.uploads)) == 2  # noqa: PLR2004
    assert await _saved_games(instance, test_ids) == [12, 12]
