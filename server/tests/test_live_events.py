"""Live updates: event streams for the instance and for one test, over SSE.

The browser opens a stream, then refetches the REST snapshot; every event after that
carries a REST model, so the page patches its copy instead of reloading.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from conftest import drawn_pairs, raw_worker, setup_test

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance

THREADS = 4
# Pairs 10-19 of a Batch that already finished 0-9 as draws: Dev wins every one.
WINNING_PAIRS = {
    "finished": "0-19",
    "pentanomial": [0, 0, 10, 0, 10],
    "wins": 20,
    "losses": 0,
    "draws": 20,
    "endings": {"normal": 40},
}


async def test_a_test_stream_sends_the_test_as_a_worker_reports(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with (
        instance.events(f"/api/v1/tests/{test_id}/events") as stream,
        raw_worker(instance, token, threads=THREADS) as worker,
    ):
        batch = await worker.request_batch()
        assert batch is not None
        leased = await stream.next_event()
        await stream.next_event()  # the bench
        await worker.report(batch["id"], **drawn_pairs("0-9", 10))
        reported = await stream.next_event()

    assert stream.status == HTTPStatus.OK
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert stream.headers["x-accel-buffering"] == "no"
    assert leased["type"] == "test.updated"
    assert leased["test"]["state"] == "running"
    assert reported["type"] == "test.updated"
    assert reported["test"] == (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert reported["test"]["results"]["pentanomial"] == [0, 0, 10, 0, 0]


async def test_each_report_that_finishes_pairs_adds_a_point_to_the_history(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with (
        instance.events(f"/api/v1/tests/{test_id}/events") as stream,
        raw_worker(instance, token, threads=THREADS) as worker,
    ):
        batch = await worker.request_batch()
        assert batch is not None
        assert (await stream.next_event())["point"] is None
        await stream.next_event()  # the bench
        await worker.report(batch["id"], **drawn_pairs("0-9", 10))
        instance.clock.advance(timedelta(minutes=1))
        await worker.report(batch["id"], **drawn_pairs("0-9", 10))  # a replay
        await worker.report(batch["id"], **WINNING_PAIRS)
        events = [await stream.next_event() for _ in range(3)]

    history = (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json()
    assert [p["pairs"] for p in history["points"]] == [10, 20]
    assert [p["at"] for p in history["points"]] == [
        "2026-01-01T12:00:00Z",
        "2026-01-01T12:01:00Z",
    ]
    assert history["points"][0]["elo"]["value"] == pytest.approx(0, abs=1e-9)  # all draws
    assert history["points"][1]["elo"]["value"] > 0
    # Each event carries the latest point, so a replayed one adds nothing new.
    assert [e["point"] for e in events] == [
        history["points"][0],
        history["points"][0],
        history["points"][1],
    ]


async def test_the_instance_stream_sends_every_tests_changes(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    first, _ = await setup_test(instance, stub_engine, games=200)

    async with instance.events("/api/v1/events") as stream:
        second = await instance.create_test("stub", dev_ref="patch", base_ref="main")
        created = await stream.next_event()

    assert created["type"] == "test.updated"
    assert created["test"]["id"] == second["id"] != first
    assert created["test"]["state"] == "pending"


async def test_a_test_stream_sends_only_that_tests_changes(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)

    async with instance.events(f"/api/v1/tests/{test_id}/events") as stream:
        await instance.create_test("stub", dev_ref="patch", base_ref="main")

        assert await stream.no_event_yet()


async def test_a_signed_out_visitor_gets_no_stream(instance: Instance) -> None:
    async with instance.events("/api/v1/events") as stream:
        pass

    assert stream.status == HTTPStatus.UNAUTHORIZED
    assert stream.problem()["type"] == "unauthenticated"


async def test_a_bearer_request_is_never_streamed_on_the_cookie(instance: Instance) -> None:
    await instance.create_first_admin()

    async with instance.events(
        "/api/v1/events", headers={"Authorization": "Bearer plf_not_a_token"}
    ) as stream:
        pass

    assert stream.status == HTTPStatus.UNAUTHORIZED


async def test_an_unknown_test_has_no_stream_or_history(instance: Instance) -> None:
    await instance.create_first_admin()

    async with instance.events("/api/v1/tests/999/events") as stream:
        pass
    history = await instance.client.get("/api/v1/tests/999/history")

    assert stream.status == HTTPStatus.NOT_FOUND
    assert stream.problem()["type"] == "test-not-found"
    assert history.status_code == HTTPStatus.NOT_FOUND
