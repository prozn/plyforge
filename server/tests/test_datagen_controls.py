"""Controlling a Datagen run: pause, resume, cancel, finish and edit it, who may, and what
its History keeps. And how runs share the workers with tests."""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from stub_engine import DATAGEN_ARGS, DATAGEN_COMMAND
from test_datagen_runs import (
    CRASH,
    RUNS,
    THREE_GAMES,
    create_run,
    datagen,
    datagen_worker,
    download,
    history,
    lease,
    send_chunk,
    send_failure,
    set_up_datagen,
)
from test_fairness import new_test

from conftest import race
from plyforge.db import Database
from plyforge.training_data import TrainingDataStore
from plyforge.workers import LEASE

if TYPE_CHECKING:
    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartInstance

__all__ = ["datagen"]  # the fixture


async def act(browser: httpx2.AsyncClient, run: dict, action: str) -> dict:
    response = await browser.post(f"{RUNS}/{run['id']}/{action}")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def edit(browser: httpx2.AsyncClient, run: dict, **changes: object) -> httpx2.Response:
    return await browser.patch(f"{RUNS}/{run['id']}", json=changes)


async def view(instance: Instance, run: dict) -> dict:
    return (await instance.client.get(f"{RUNS}/{run['id']}")).json()


async def happened(instance: Instance, run: dict) -> list[tuple[str, str | None, dict]]:
    """The run's History, oldest first: what was done, by whom, and the details."""
    return [
        (entry["action"].removeprefix("datagen_run."), entry["actor"], entry["details"])
        for entry in reversed(await history(instance, run))
    ]


async def test_pausing_stops_the_worker_at_its_next_call_keeping_its_chunks(
    datagen: Instance,
) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        await send_chunk(worker, batch, 0, THREE_GAMES)
        paused = await act(datagen.client, run, "pause")
        nothing = await worker.request_batch(bench=False)
        # The Chunk it finished meanwhile counts, and the lease ends with the reply.
        told = await send_chunk(worker, batch, 1, THREE_GAMES)
        late = await send_chunk(worker, batch, 2, THREE_GAMES)

    assert paused["state"] == "paused"
    assert paused["actions"] == ["resume", "edit", "finish", "cancel"]
    assert nothing is None
    assert (told.status_code, told.json()["action"]) == (HTTPStatus.OK, "stop")
    assert (late.status_code, late.json()["type"]) == (HTTPStatus.GONE, "lease-expired")
    after = await view(datagen, run)
    assert (after["state"], after["chunks"], after["workers"]) == ("paused", 2, 0)


async def test_resuming_queues_the_run_and_offers_its_unfinished_chunks_again(
    datagen: Instance,
) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        await send_chunk(worker, batch, 1, THREE_GAMES)
        await act(datagen.client, run, "pause")
        await worker.report(batch["id"])
        resumed = await act(datagen.client, run, "resume")
        again = await lease(worker)

    assert resumed["state"] == "pending"
    unfinished = [chunk for chunk in batch["chunks"] if chunk["index"] != 1]
    assert again["chunks"][: len(unfinished)] == unfinished
    assert (await view(datagen, run))["state"] == "running"


async def test_resuming_before_the_worker_hears_of_the_pause_keeps_it_playing(
    datagen: Instance,
) -> None:
    run = await create_run(datagen.client)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        await act(datagen.client, run, "pause")
        await act(datagen.client, run, "resume")
        told = await worker.report(batch["id"])

    assert told.json()["action"] == "continue"
    # A worker holds a live Batch of it again, so it is running, not queued.
    assert (await view(datagen, run))["state"] == "running"


@pytest.mark.parametrize(
    ("action", "state", "told"),
    # A worker told to finish plays out the Chunks it has begun; one told to stop kills them.
    [("finish", "finished", "finish"), ("cancel", "cancelled", "stop")],
)
async def test_ending_a_run_by_hand_still_takes_the_chunks_in_flight(
    datagen: Instance, action: str, state: str, told: str
) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        ended = await act(datagen.client, run, action)
        datagen.clock.advance(LEASE)
        reply = await worker.report(batch["id"])
        in_flight = await send_chunk(worker, batch, 0, THREE_GAMES)
        nothing = await worker.request_batch(bench=False)

    assert (ended["state"], ended["actions"]) == (state, [])
    assert ended["finished_at"] == "2026-01-01T12:00:00Z"
    assert reply.json()["action"] == told
    assert (in_flight.status_code, in_flight.json()["action"]) == (HTTPStatus.OK, told)
    assert nothing is None
    after = await view(datagen, run)
    assert (after["state"], after["chunks"], after["finished_at"]) == (
        state,
        1,
        ended["finished_at"],
    )


async def test_a_restart_does_not_bring_back_the_leases_of_an_ended_run(
    start_instance: StartInstance, stub_engine: StubEngineRepo
) -> None:
    """Ended by hand, so after the instance last heard from a worker, as a lease that ran
    out while it was down is."""
    async with start_instance() as before:
        await set_up_datagen(before, stub_engine)
        run = await create_run(before.client)
        async with datagen_worker(before) as worker:
            await lease(worker)
        before.clock.advance(timedelta(minutes=1))
        await act(before.client, run, "cancel")
        before.clock.advance(timedelta(minutes=1))

    async with start_instance() as after:
        # The log is all that shows it until the workers pages show datagen Batches.
        messages = after.caplog.messages

    assert not [message for message in messages if message.startswith("Extended")]


async def test_an_action_the_run_is_past_is_refused(datagen: Instance) -> None:
    """Cancelled stands for both ends, and the actions' shared check for each of them."""
    run = await create_run(datagen.client)

    early = await datagen.client.post(f"{RUNS}/{run['id']}/resume")
    await act(datagen.client, run, "cancel")
    late = await datagen.client.post(f"{RUNS}/{run['id']}/finish")
    edited = await edit(datagen.client, run, target_positions=5)

    for refused in (early, late, edited):
        assert refused.status_code == HTTPStatus.CONFLICT
        assert refused.json()["type"] == "datagen-run-state-conflict"
    assert early.json()["detail"] == (
        f"Datagen run {run['id']} is queued; only a paused run allows that."
    )


async def test_an_unknown_run_takes_no_action(instance: Instance) -> None:
    await instance.create_first_admin()

    paused = await instance.client.post(f"{RUNS}/404/pause")
    entries = await instance.client.get(f"{RUNS}/404/audit")

    for refused in (paused, entries):
        assert refused.status_code == HTTPStatus.NOT_FOUND
        assert refused.json()["type"] == "datagen-run-not-found"


async def test_edits_apply_from_the_next_batch(datagen: Instance) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as later:
        batch = await lease(worker)
        edited = await edit(
            datagen.client,
            run,
            priority=5,
            throughput=250,
            target_positions=2_000_000,
            extra_args="--soft-nodes 100",
        )
        told = await worker.report(batch["id"])
        nxt = await lease(later)

    assert edited.status_code == HTTPStatus.OK, edited.text
    after = edited.json()
    assert (after["priority"], after["throughput"]) == (5, 250)
    assert (after["target_positions"], after["extra_args"]) == (2_000_000, "--soft-nodes 100")
    assert told.json()["action"] == "continue"
    assert nxt["extra_args"] == "--soft-nodes 100"


async def test_a_paused_run_takes_edits_and_stays_paused(datagen: Instance) -> None:
    run = await create_run(datagen.client)
    await act(datagen.client, run, "pause")

    edited = await edit(datagen.client, run, extra_args="")

    assert edited.status_code == HTTPStatus.OK, edited.text
    assert (edited.json()["state"], edited.json()["extra_args"]) == ("paused", "")


async def test_the_games_per_chunk_never_change(datagen: Instance) -> None:
    run = await create_run(datagen.client)

    edited = await edit(datagen.client, run, games_per_chunk=5, throughput=50)

    assert edited.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [error["loc"] for error in edited.json()["errors"]] == [["body", "games_per_chunk"]]
    assert await view(datagen, run) == run


async def test_a_target_edited_below_what_the_run_has_finishes_it(datagen: Instance) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        await send_chunk(worker, batch, 0, THREE_GAMES)
        edited = await edit(datagen.client, run, target_positions=484)
        told = await worker.report(batch["id"])

    assert edited.json()["state"] == "finished"
    assert told.json()["action"] == "finish"
    assert (await happened(datagen, run))[-2:] == [
        ("edited", "ada", {"target_positions": {"from": 1_000_000, "to": 484}}),
        ("finished", None, {"positions": 484}),
    ]


async def test_a_pause_behind_the_chunk_that_reaches_the_target_is_refused(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """A control reads the run's state only once it holds the run's lock, or it would bring
    the finished run back."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        await set_up_datagen(instance, stub_engine)
        run = await create_run(instance.client, games_per_chunk=3, target_positions=1)
        async with datagen_worker(instance) as worker:
            batch = await lease(worker)
            accepted, paused = await race(
                own_database,
                "SELECT 1 FROM datagen_runs FOR UPDATE",
                lambda: send_chunk(worker, batch, 0, THREE_GAMES),
                lambda: instance.client.post(f"{RUNS}/{run['id']}/pause"),
                at="FROM datagen_runs",
            )
        after = await view(instance, run)

    assert accepted.json()["action"] == "finish"
    assert paused.status_code == HTTPStatus.CONFLICT
    assert after["state"] == "finished"


async def authored(instance: Instance) -> tuple[httpx2.AsyncClient, dict]:
    """A run whose author, bob, is a member with the datagen permission."""
    bob = await instance.join("bob", datagen_permission=True)
    return bob, await create_run(bob)


async def test_only_the_author_and_approvers_control_a_run(datagen: Instance) -> None:
    bob, run = await authored(datagen)
    vic = await datagen.join("vic", role="approver")
    carol = await datagen.join("carol")

    for action in ("pause", "resume", "finish", "cancel"):
        refused = await carol.post(f"{RUNS}/{run['id']}/{action}")
        assert refused.status_code == HTTPStatus.FORBIDDEN
        assert refused.json()["type"] == "datagen-run-forbidden"
    refused = await edit(carol, run, extra_args="")
    assert refused.status_code == HTTPStatus.FORBIDDEN
    for browser in (bob, vic):
        await act(browser, run, "pause")
        await act(browser, run, "resume")
        edited = await edit(browser, run, target_positions=5_000)
        assert edited.status_code == HTTPStatus.OK, edited.text
    assert (await act(bob, run, "cancel"))["state"] == "cancelled"


@pytest.mark.parametrize(("setting", "value"), [("priority", 5), ("throughput", 200)])
async def test_an_author_who_is_no_approver_leaves_the_scheduling(
    datagen: Instance, setting: str, value: int
) -> None:
    bob, run = await authored(datagen)

    refused = await edit(bob, run, target_positions=5_000, **{setting: value})
    # Sent back as it is, it is no choice.
    unchanged = await edit(bob, run, target_positions=5_000, **{setting: run[setting]})

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert refused.json()["type"] == f"{setting}-forbidden"
    assert [error["loc"] for error in refused.json()["errors"]] == [["body", setting]]
    assert unchanged.status_code == HTTPStatus.OK, unchanged.text


async def test_the_history_keeps_what_happened_to_the_run(datagen: Instance) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)
    vic = await datagen.join("vic", role="approver")

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        failing = await lease(worker)
        await send_failure(worker, failing, **CRASH)
        await worker.restart()
        await act(vic, run, "pause")
        await act(datagen.client, run, "resume")
        await edit(datagen.client, run, target_positions=484, extra_args="", throughput=100)
        # Nothing changed, so nothing to note.
        await edit(datagen.client, run, target_positions=484)
        await send_chunk(other, await lease(other), 0, THREE_GAMES)

    created, blocked, unblocked, *rest = await happened(datagen, run)
    assert created[:2] == ("created", "ada")
    assert blocked[:2] == ("worker_blocked", None)
    assert blocked[2]["reason"] == "datagen_failed"
    assert (unblocked[0], unblocked[2]["by"]) == ("worker_unblocked", "restart")
    assert rest == [
        ("paused", "vic", {}),
        ("resumed", "ada", {}),
        (
            "edited",
            "ada",
            {
                "target_positions": {"from": 1_000_000, "to": 484},
                "extra_args": {"from": DATAGEN_ARGS, "to": ""},
            },
        ),
        ("finished", None, {"positions": 484}),
    ]


async def test_the_log_shows_what_others_did_to_a_run_and_its_priority(datagen: Instance) -> None:
    run = await create_run(datagen.client)
    vic = await datagen.join("vic", role="approver")

    await act(datagen.client, run, "pause")
    await edit(datagen.client, run, target_positions=5_000)
    await edit(datagen.client, run, priority=3)
    await act(vic, run, "resume")
    await act(vic, run, "finish")

    log = await datagen.client.get("/api/v1/audit", params={"subject_type": "datagen_run"})
    assert [(entry["action"], entry["actor"]) for entry in log.json()["items"]] == [
        ("datagen_run.finished", "vic"),
        ("datagen_run.resumed", "vic"),
        ("datagen_run.edited", "ada"),
    ]


async def test_only_members_read_a_runs_history(datagen: Instance) -> None:
    run = await create_run(datagen.client)
    await datagen.client.patch("/api/v1/instance/settings", json={"public_view": True})
    visitor, member = await datagen.browser(), await datagen.join("bob")

    refused = await visitor.get(f"{RUNS}/{run['id']}/audit")
    read = await member.get(f"{RUNS}/{run['id']}/audit")
    seen = await visitor.get(f"{RUNS}/{run['id']}")

    assert refused.status_code == HTTPStatus.UNAUTHORIZED
    assert read.json()["total"] == 1
    assert seen.json()["actions"] == []


async def test_a_controls_event_reaches_the_runs_stream(datagen: Instance) -> None:
    run = await create_run(datagen.client)

    async with datagen.events(f"{RUNS}/{run['id']}/events") as stream:
        await act(datagen.client, run, "pause")
        event = await stream.next_event()

    assert (event["type"], event["run"]["state"]) == ("datagen_run.updated", "paused")


async def delete_data(browser: httpx2.AsyncClient, run: dict) -> httpx2.Response:
    return await browser.delete(f"{RUNS}/{run['id']}/training-data")


async def with_data(instance: Instance, run: dict) -> dict:
    """Have a worker play the run's first Chunk, of three games."""
    async with datagen_worker(instance) as worker:
        accepted = await send_chunk(worker, await lease(worker), 0, THREE_GAMES)
    assert accepted.status_code == HTTPStatus.OK, accepted.text
    return await view(instance, run)


async def test_an_author_deletes_an_ended_runs_training_data_and_keeps_its_record(
    datagen: Instance,
) -> None:
    bob = await datagen.join("bob", datagen_permission=True)
    run = await create_run(bob, games_per_chunk=3, target_positions=484)
    ended = await with_data(datagen, run)
    path = TrainingDataStore(datagen.data_dir / "training-data").path(run["id"])
    assert path.is_file()

    async with datagen.events(f"{RUNS}/{run['id']}/events") as stream:
        deleted = await delete_data(bob, run)
        event = await stream.next_event()

    gone = await download(datagen, run)
    again = await delete_data(bob, run)
    assert (ended["state"], ended["data_deleted"]) == ("finished", False)
    assert ended["actions"] == ["delete_training_data"]
    assert deleted.status_code == HTTPStatus.OK, deleted.text
    after = {**ended, "data_deleted": True, "data_bytes": 0, "actions": []}
    assert deleted.json() == await view(datagen, run) == event["run"] == after
    assert (gone.status_code, gone.json()["type"]) == (HTTPStatus.GONE, "training-data-deleted")
    assert (again.status_code, again.json()["type"]) == (HTTPStatus.GONE, "training-data-deleted")
    assert not path.exists()
    assert (await happened(datagen, run))[-1] == (
        "training_data_deleted",
        "bob",
        {"bytes": len(THREE_GAMES)},
    )


async def test_an_approver_deletes_anyones_training_data_and_other_members_may_not(
    datagen: Instance,
) -> None:
    bob = await datagen.join("bob", datagen_permission=True)
    run = await create_run(bob, games_per_chunk=3, target_positions=484)
    await with_data(datagen, run)
    vic = await datagen.join("vic", role="approver")
    carol = await datagen.join("carol", datagen_permission=True)

    refused = await delete_data(carol, run)
    kept = await download(datagen, run)
    deleted = await delete_data(vic, run)

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert refused.json()["type"] == "datagen-run-forbidden"
    assert kept.content == THREE_GAMES
    assert deleted.json()["data_deleted"] is True
    log = await datagen.client.get("/api/v1/audit", params={"subject_type": "datagen_run"})
    assert [(entry["action"], entry["actor"]) for entry in log.json()["items"]] == [
        ("datagen_run.training_data_deleted", "vic")
    ]


async def test_only_an_ended_run_with_training_data_has_it_deleted(datagen: Instance) -> None:
    going = await create_run(datagen.client, games_per_chunk=3)
    await with_data(datagen, going)
    empty = await create_run(datagen.client)
    cancelled = await act(datagen.client, empty, "cancel")

    running = await delete_data(datagen.client, going)
    await act(datagen.client, going, "pause")
    paused = await delete_data(datagen.client, going)
    nothing = await delete_data(datagen.client, empty)

    for refused in (running, paused):
        assert refused.status_code == HTTPStatus.CONFLICT
        assert refused.json()["type"] == "datagen-run-state-conflict"
    assert (await download(datagen, going)).content == THREE_GAMES
    assert cancelled["actions"] == []
    assert (nothing.status_code, nothing.json()["type"]) == (404, "no-training-data")


async def test_a_chunk_in_flight_when_the_training_data_is_deleted_is_dropped(
    datagen: Instance,
) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)
    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        await send_chunk(worker, batch, 0, THREE_GAMES)
        await act(datagen.client, run, "finish")
        deleted = await delete_data(datagen.client, run)
        late = await send_chunk(worker, batch, 1, THREE_GAMES)
        # Sent again after a dropped connection, say.
        repeated = await send_chunk(worker, batch, 0, THREE_GAMES)

    assert (late.status_code, late.json()["type"]) == (HTTPStatus.GONE, "lease-expired")
    assert (repeated.status_code, repeated.json()["action"]) == (HTTPStatus.OK, "stop")
    assert await view(datagen, run) == deleted.json()


async def test_training_data_a_crash_left_after_its_deletion_goes_at_the_next_start(
    start_instance: StartInstance, stub_engine: StubEngineRepo
) -> None:
    async with start_instance() as before:
        await set_up_datagen(before, stub_engine)
        run = await create_run(before.client, games_per_chunk=3, target_positions=484)
        await with_data(before, run)
        await delete_data(before.client, run)
        path = TrainingDataStore(before.data_dir / "training-data").path(run["id"])
        path.write_bytes(THREE_GAMES)  # as if it had stopped before it got to the file

    async with start_instance():
        left = path.exists()

    assert not left


@pytest.fixture
async def shared(instance: Instance, stub_engine: StubEngineRepo) -> Instance:
    """The instance, whose stub engine plays both tests and Datagen runs."""
    await instance.register_stub_engine(stub_engine)
    response = await instance.client.patch(
        "/api/v1/engines/stub", json={"datagen_command": DATAGEN_COMMAND}
    )
    assert response.status_code == HTTPStatus.OK, response.text
    return instance


async def test_the_highest_priority_goes_first_whichever_kind_of_work_it_is(
    shared: Instance,
) -> None:
    run = await create_run(shared.client)
    await new_test(shared, priority=1)

    async with datagen_worker(shared) as one, datagen_worker(shared) as two:
        # The run waits, though nobody plays it, until it outranks the test.
        kinds = [(await lease(one))["kind"], (await lease(two))["kind"]]
        await edit(shared.client, run, priority=2)
        moved = [(await lease(one))["kind"], (await lease(two))["kind"]]

    assert kinds == ["test", "test"]
    assert moved == ["datagen", "datagen"]


async def test_a_test_and_a_run_of_one_priority_share_threads_by_throughput(
    shared: Instance,
) -> None:
    await new_test(shared, throughput=100)
    await create_run(shared.client, throughput=200)

    kinds = []
    for _ in range(6):
        # Each worker in turn joins while the others still play their Batches.
        async with datagen_worker(shared) as joining:
            kinds.append((await lease(joining))["kind"])

    # Twice the throughput, twice the workers. A tie goes to the test.
    assert kinds == ["datagen", "test", "datagen", "datagen", "test", "datagen"]


async def test_a_paused_run_gives_its_workers_to_the_tests(shared: Instance) -> None:
    run = await create_run(shared.client, priority=1)
    await new_test(shared)

    async with datagen_worker(shared) as worker:
        batch = await lease(worker)
        await act(shared.client, run, "pause")
        await worker.report(batch["id"])
        shared.clock.advance(timedelta(seconds=1))
        nxt = await lease(worker)

    assert (batch["kind"], nxt["kind"]) == ("datagen", "test")
