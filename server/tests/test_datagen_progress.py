"""Following Datagen runs: the list, live events, the ETA and what the Public view shows."""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import pytest
from test_datagen_runs import (
    CRASH,
    RUNS,
    THREE_GAMES,
    WEIGHTS,
    WEIGHTS_SHA,
    create_run,
    datagen,
    datagen_worker,
    lease,
    send_bench,
    send_chunk,
    send_failure,
)
from test_networks import upload

from plyforge.events import Broker
from plyforge.fairness import WorkId, WorkKind
from plyforge.workers import LEASE

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance

__all__ = ["datagen"]  # the fixture

# The positions in THREE_GAMES, as the recordings' README says.
POSITIONS = 484


async def view(instance: Instance, run: dict) -> dict:
    return (await instance.client.get(f"{RUNS}/{run['id']}")).json()


async def test_runs_are_listed_newest_first_a_page_at_a_time(datagen: Instance) -> None:
    older, newer = await create_run(datagen.client), await create_run(datagen.client)

    whole = (await datagen.client.get(RUNS)).json()
    second = (await datagen.client.get(RUNS, params={"limit": 1, "offset": 1})).json()

    assert whole["items"] == [newer, older]
    assert (second["items"], second["total"]) == ([older], 2)


async def test_the_eta_follows_the_recent_pace_of_the_threads_playing_now(
    datagen: Instance,
) -> None:
    """Two threads that play a Chunk each in a minute make 968 positions a minute, so
    another 9,680 take them 10 minutes, and four such threads 5."""
    run = await create_run(datagen.client, games_per_chunk=3, target_positions=22 * POSITIONS)

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as joins:
        queued = await view(datagen, run)
        batch = await lease(worker)
        unknown = await view(datagen, run)
        datagen.clock.advance(timedelta(minutes=1))
        # Its other thread is still to finish, at the same pace as far as anyone can tell.
        await send_chunk(worker, batch, 0, THREE_GAMES)
        first = await view(datagen, run)
        await send_chunk(worker, batch, 1, THREE_GAMES)
        alone = await view(datagen, run)
        await lease(joins)
        together = await view(datagen, run)
        datagen.clock.advance(LEASE)
        nobody = await view(datagen, run)

    assert (queued["workers"], queued["eta_seconds"]) == (0, None)
    assert (unknown["workers"], unknown["eta_seconds"]) == (1, None)
    assert first["eta_seconds"] == 21 * 30
    assert (alone["workers"], alone["eta_seconds"]) == (1, 600)
    assert (together["workers"], together["eta_seconds"]) == (2, 300)
    assert (nobody["workers"], nobody["eta_seconds"]) == (0, None)


async def test_a_runs_stream_sends_it_as_chunks_are_accepted_until_it_finishes(
    datagen: Instance,
) -> None:
    run = await create_run(datagen.client, games_per_chunk=3, target_positions=2 * POSITIONS)

    async with (
        datagen.events(f"{RUNS}/{run['id']}/events") as stream,
        datagen_worker(datagen) as worker,
    ):
        batch = await lease(worker)
        leased = await stream.next_event()
        await send_chunk(worker, batch, 0, THREE_GAMES)
        accepted = await stream.next_event()
        partway = await view(datagen, run)
        await send_chunk(worker, batch, 1, THREE_GAMES)
        finished = await stream.next_event()

    assert stream.headers["content-type"].startswith("text/event-stream")
    assert (leased["type"], leased["run"]["state"]) == ("datagen_run.updated", "running")
    assert accepted == {"type": "datagen_run.updated", "run": partway}
    assert (partway["chunks"], partway["positions"]) == (1, POSITIONS)
    assert (finished["run"]["state"], finished["run"]["chunks"]) == ("finished", 2)


async def test_a_runs_stream_sends_the_bench_and_blocks_as_they_change(
    datagen: Instance, stub_engine: StubEngineRepo
) -> None:
    stub_engine.commit(bench=5, message="No bench", branch="quiet", bench_line=False)
    await datagen.client.patch("/api/v1/engines/stub/profiles/default", json={"check_bench": False})
    run = await create_run(datagen.client, ref="quiet")

    async with (
        datagen.events(f"{RUNS}/{run['id']}/events") as stream,
        datagen_worker(datagen) as worker,
    ):
        batch = await lease(worker)
        await stream.next_event()
        await send_bench(worker, batch, 5, 5)
        benched = await stream.next_event()
        await send_failure(worker, batch, **CRASH)
        blocked = await stream.next_event()
        await worker.restart()
        restarted = await stream.next_event()

    assert benched["run"]["revision"]["bench"] == 5
    assert [block["reason"] for block in blocked["run"]["blocks"]] == ["datagen_failed"]
    assert restarted["run"]["blocks"] == []


async def test_the_instance_stream_sends_every_runs_changes(datagen: Instance) -> None:
    async with datagen.events("/api/v1/events") as stream:
        run = await create_run(datagen.client)
        created = await stream.next_event()

    assert created == {"type": "datagen_run.updated", "run": run}


def test_a_run_and_a_test_of_one_id_have_streams_of_their_own() -> None:
    broker = Broker[str]()

    with (
        broker.subscribe(WorkId(WorkKind.TEST, 1)) as test,
        broker.subscribe(WorkId(WorkKind.DATAGEN, 1)) as run,
    ):
        broker.publish(WorkId(WorkKind.DATAGEN, 1), "a Chunk", public_event="a Chunk")

        assert run.receive_nowait() == "a Chunk"
        with pytest.raises(anyio.WouldBlock):
            test.receive_nowait()


async def test_an_unknown_run_has_no_stream(instance: Instance) -> None:
    await instance.create_first_admin()

    async with instance.events(f"{RUNS}/999/events") as stream:
        pass

    assert stream.status == HTTPStatus.NOT_FOUND
    assert stream.problem()["type"] == "datagen-run-not-found"


async def test_the_public_view_shows_runs_without_private_details(
    datagen: Instance, stub_engine: StubEngineRepo
) -> None:
    await upload(datagen.client, WEIGHTS, name="Main")
    await datagen.client.patch("/api/v1/instance/settings", json={"public_view": True})
    sha = stub_engine.sha("main")
    run = await create_run(datagen.client, ref=sha, network=WEIGHTS_SHA, games_per_chunk=3)
    visitor = await datagen.browser()
    path = f"{RUNS}/{run['id']}"

    async with (
        datagen_worker(datagen) as worker,
        datagen.events(f"{path}/events", browser=visitor) as stream,
    ):
        batch = await lease(worker)
        await stream.next_event()
        await send_chunk(worker, batch, 0, THREE_GAMES)
        await stream.next_event()
        await send_failure(worker, batch, **CRASH)
        event = await stream.next_event()

    member = (await datagen.client.get(path)).json()
    shown = (await visitor.get(path)).json()
    (block,), (known,) = shown["blocks"], member["blocks"]
    assert known["detail"] == "exited with 1"
    assert block["worker"] == f"ada · {known['worker_id'][:8]}"
    assert block["detail"] is None
    # Everything else is what members see, as for a test of a public repository, but for
    # the controls.
    assert shown["actions"] == []
    assert {**shown, "blocks": [], "actions": []} == {**member, "blocks": [], "actions": []}
    assert event["run"] == shown
    assert (await visitor.get(RUNS)).json()["items"] == [shown]
    for private in ("training-data", f"workers/{known['worker_id']}/log"):
        refused = await visitor.get(f"{path}/{private}")
        assert refused.status_code == HTTPStatus.UNAUTHORIZED
