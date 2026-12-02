"""Controlling a test while it runs: pause, resume, cancel, finish, delete and editing
its priority and throughput.

Workers learn of an action at their next report, stop fastchess and keep the pairs
they have already reported.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import pytest
from fake_fastchess import Staging
from report_hook import ReportHook
from stub_engine import DEFAULT_BENCH

from conftest import PATCH_BENCH, drawn_pairs, raw_worker, setup_test
from plyforge_worker import worker as worker_loop

if TYPE_CHECKING:
    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

THREADS = 4


async def _act(instance: Instance, test_id: int, action: str) -> dict:
    response = await instance.client.post(f"/api/v1/tests/{test_id}/{action}")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def _test(instance: Instance, test_id: int) -> dict:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()


async def test_pausing_stops_the_worker_at_its_next_report_keeping_reported_pairs(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await worker.report(batch["id"], **drawn_pairs("0-9", 10))
        paused = await _act(instance, test_id, "pause")
        reply = await worker.report(batch["id"], **drawn_pairs("0-11", 12))
        late = await worker.report(batch["id"], **drawn_pairs("0-13", 14))
        nothing = await worker.request_batch()

    assert paused["state"] == "paused"
    # No ETA while paused, though the worker hasn't heard yet (ADR 0004).
    assert paused["eta_seconds"] is None
    assert reply.status_code == HTTPStatus.OK
    assert reply.json()["action"] == "stop"
    # The report that carried the stop counts; the Batch's lease ended with it.
    assert late.status_code == HTTPStatus.GONE
    assert nothing is None
    test = await _test(instance, test_id)
    assert test["state"] == "paused"
    assert test["results"]["pentanomial"] == [0, 0, 12, 0, 0]


async def test_resuming_puts_the_test_back_in_the_queue_with_its_unreported_pairs(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await _act(instance, test_id, "pause")
        await worker.report(batch["id"], **drawn_pairs("0-11", 12))
        resumed = await _act(instance, test_id, "resume")
        again = await worker.request_batch()

    # Queued until a worker takes it, though it has played before.
    assert resumed["state"] == "pending"
    assert (await _test(instance, test_id))["state"] == "running"
    assert again is not None
    assert range(again["pair_start"], again["pair_start"] + again["pair_count"]) == range(
        12, batch["pair_start"] + batch["pair_count"]
    )


async def test_resuming_before_the_worker_hears_of_the_pause_keeps_it_playing(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await _act(instance, test_id, "pause")
        resumed = await _act(instance, test_id, "resume")
        reply = await worker.report(batch["id"], **drawn_pairs("0-9", 10))

    assert resumed["state"] == "pending"
    assert reply.json()["action"] == "continue"
    # A worker holds a live Batch of it again, so it is running, not queued.
    assert (await _test(instance, test_id))["state"] == "running"


async def test_resuming_before_the_worker_benches_keeps_it_playing(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        await _act(instance, test_id, "pause")
        await _act(instance, test_id, "resume")
        reply = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={
                "dev": {"nodes": [PATCH_BENCH] * THREADS, "nps": [1e6] * THREADS},
                "base": {"nodes": [DEFAULT_BENCH] * THREADS, "nps": [1e6] * THREADS},
            },
        )

    assert reply.json()["action"] == "play"
    assert (await _test(instance, test_id))["state"] == "running"


async def test_a_refusal_calls_a_pending_test_queued(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)

    response = await instance.client.post(f"/api/v1/tests/{test_id}/resume")

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["detail"] == (
        f"Test {test_id} is queued; only a paused test allows that."
    )


@pytest.mark.parametrize(("action", "state"), [("finish", "finished"), ("cancel", "cancelled")])
async def test_finishing_or_cancelling_stops_workers_but_counts_reports_in_flight(
    instance: Instance, stub_engine: StubEngineRepo, action: str, state: str
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await worker.report(batch["id"], **drawn_pairs("0-9", 10))
        ended = await _act(instance, test_id, action)
        reply = await worker.report(batch["id"], **drawn_pairs("0-11", 12))
        final = await worker.report(batch["id"], **drawn_pairs("0-13", 14))
        nothing = await worker.request_batch()

    assert ended["state"] == state
    assert ended["finished_at"] == "2026-01-01T12:00:00Z"
    assert reply.json()["action"] == "stop"
    # Unlike a verdict, the results aren't frozen: the worker's final report counts.
    assert final.status_code == HTTPStatus.OK
    assert nothing is None
    test = await _test(instance, test_id)
    assert test["state"] == state
    assert test["verdict"] is None
    assert test["results"]["pentanomial"] == [0, 0, 14, 0, 0]
    assert test["stats"]["pairs"] == test["results"]["games"] // 2
    assert test["eta_seconds"] is None


async def test_a_worker_benching_a_paused_test_is_told_to_stop(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        await _act(instance, test_id, "pause")
        reply = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={
                "dev": {"nodes": [PATCH_BENCH] * THREADS, "nps": [1e6] * THREADS},
                "base": {"nodes": [DEFAULT_BENCH] * THREADS, "nps": [1e6] * THREADS},
            },
        )

    assert reply.json()["action"] == "stop"


@pytest.mark.parametrize(
    ("first", "then"),
    [
        ("finish", "pause"),
        ("finish", "resume"),
        ("cancel", "finish"),
        ("finish", "cancel"),
        ("pause", "pause"),
    ],
)
async def test_an_action_the_test_is_past_is_refused(
    instance: Instance, stub_engine: StubEngineRepo, first: str, then: str
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)
    await _act(instance, test_id, first)

    response = await instance.client.post(f"/api/v1/tests/{test_id}/{then}")

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["type"] == "test-state-conflict"


async def _edit(instance: Instance, test_id: int, **changes: object) -> httpx2.Response:
    return await instance.client.patch(f"/api/v1/tests/{test_id}", json=changes)


async def test_a_priority_raised_mid_batch_applies_from_the_next_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    first, token = await setup_test(instance, stub_engine, games=200)
    second = (await instance.create_test("stub", dev_ref="patch", base_ref="main", games=200))["id"]

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        assert batch["test_id"] == first
        edited = await _edit(instance, second, priority=5, throughput=250)
        reply = await worker.report(batch["id"], **drawn_pairs("0-9", 10))
        nxt = await worker.request_batch()

    assert edited.status_code == HTTPStatus.OK, edited.text
    assert (edited.json()["priority"], edited.json()["throughput"]) == (5, 250)
    # A higher priority never interrupts a running Batch.
    assert reply.json()["action"] == "continue"
    assert nxt is not None
    assert nxt["test_id"] == second


async def test_a_throughput_raised_mid_batch_applies_from_the_next_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    older, token = await setup_test(instance, stub_engine, games=2000)
    newer = (await instance.create_test("stub", dev_ref="patch", base_ref="main", games=2000))["id"]

    async with (
        raw_worker(instance, token, threads=THREADS) as first,
        raw_worker(instance, token, threads=THREADS) as second,
        raw_worker(instance, token, threads=THREADS) as third,
    ):
        on_older = await first.request_batch()
        on_newer = await second.request_batch()
        assert on_older is not None
        assert on_newer is not None
        # Tied at 4 threads each; a tie would go to the older test.
        edited = await _edit(instance, newer, throughput=300)
        reply = await second.report(on_newer["id"], **drawn_pairs("", 0))
        nxt = await third.request_batch()

    assert (on_older["test_id"], on_newer["test_id"]) == (older, newer)
    assert edited.status_code == HTTPStatus.OK, edited.text
    assert reply.json()["action"] == "continue"
    # (4 + 4) / 300 is under (4 + 4) / 100: the newer test is further from its share.
    assert nxt is not None
    assert nxt["test_id"] == newer


async def test_a_paused_test_takes_edits_too(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)
    await _act(instance, test_id, "pause")

    edited = await _edit(instance, test_id, throughput=50)

    assert edited.status_code == HTTPStatus.OK, edited.text
    assert (edited.json()["priority"], edited.json()["throughput"]) == (0, 50)


async def test_no_other_setting_changes_after_creation(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)

    edited = await _edit(instance, test_id, tc="60+0.6")

    assert edited.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert (await _test(instance, test_id))["tc"] == "10+0.1"


@pytest.mark.parametrize("action", ["finish", "cancel"])
async def test_an_ended_test_takes_no_edits(
    instance: Instance, stub_engine: StubEngineRepo, action: str
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)
    await _act(instance, test_id, action)

    edited = await _edit(instance, test_id, priority=3)

    assert edited.status_code == HTTPStatus.CONFLICT
    assert edited.json()["type"] == "test-state-conflict"


async def test_deleting_a_running_test_drops_its_batches_and_tells_the_streams(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with (
        raw_worker(instance, token, threads=THREADS) as worker,
        instance.events("/api/v1/events") as everything,
        instance.events(f"/api/v1/tests/{test_id}/events") as one,
    ):
        batch = await worker.request_batch()
        assert batch is not None
        await worker.report(batch["id"], **drawn_pairs("0-9", 10))
        deleted = await instance.client.delete(f"/api/v1/tests/{test_id}")
        reply = await worker.report(batch["id"], **drawn_pairs("0-11", 12))
        nothing = await worker.request_batch()
        events = [await everything.next_event() for _ in range(4)]
        last = [await one.next_event() for _ in range(4)][-1]

    assert deleted.status_code == HTTPStatus.NO_CONTENT
    # The worker drops a Batch the instance no longer has, as after its lease ran out.
    assert reply.status_code == HTTPStatus.NOT_FOUND
    assert reply.json()["type"] == "batch-not-found"
    assert nothing is None
    assert events[-1] == {"type": "test.deleted", "test_id": test_id}
    assert last == {"type": "test.deleted", "test_id": test_id}
    assert (await instance.client.get(f"/api/v1/tests/{test_id}")).status_code == (
        HTTPStatus.NOT_FOUND
    )
    assert (await instance.client.get("/api/v1/tests")).json()["total"] == 0


async def test_a_finished_test_can_be_deleted(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)
    await _act(instance, test_id, "finish")

    deleted = await instance.client.delete(f"/api/v1/tests/{test_id}")
    again = await instance.client.delete(f"/api/v1/tests/{test_id}")

    assert deleted.status_code == HTTPStatus.NO_CONTENT
    assert again.status_code == HTTPStatus.NOT_FOUND


class _FinishedPairsHook(ReportHook):
    """Sets `reported` once a report that finishes pairs has been delivered."""

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        super().__init__(inner, lambda _n, _request: None)
        self.reported = anyio.Event()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await super().handle_async_request(request)
        if self.delivered and self.delivered[-1]["finished"]:
            self.reported.set()
        return response


@pytest.mark.parametrize("action", ["pause", "finish", "cancel", "delete"])
async def test_a_real_worker_stops_fastchess_mid_batch(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=8)
    # Long enough to act between two reports: the test harness serves one request at a
    # time on its shared database connection.
    monkeypatch.setattr(worker_loop, "REPORT_INTERVAL", 1.0)
    hook = _FinishedPairsHook(instance.transport)
    # Game 3 finishes pair 0, then fastchess plays on far longer than the test waits.
    staging = Staging(pause_after=3, pause_seconds=60.0)

    async with start_worker(token, threads=1, transport=hook, staging=staging) as worker:
        with anyio.fail_after(30):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(worker.work_once)
                await hook.reported.wait()
                if action == "delete":
                    response = await instance.client.delete(f"/api/v1/tests/{test_id}")
                else:
                    response = await instance.client.post(f"/api/v1/tests/{test_id}/{action}")
                assert response.is_success, response.text

    if action == "delete":
        return
    test = await _test(instance, test_id)
    assert test["state"] == {"pause": "paused", "finish": "finished", "cancel": "cancelled"}[action]
    # Pair 0, which the worker reported before it was told to stop: Dev won both games.
    assert test["results"]["pentanomial"] == [0, 0, 0, 0, 1]
