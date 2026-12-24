"""Webhooks for Datagen runs: each event of a run's life, delivered once, in the JSON format
and as chat messages, to the webhooks whose events and Engine filter take it."""

from typing import TYPE_CHECKING

import pytest
from test_datagen_controls import act, edit
from test_datagen_runs import (
    CRASH,
    THREE_GAMES,
    create_run,
    datagen,
    datagen_worker,
    lease,
    send_chunk,
    send_failure,
)
from test_training_data_retention import BIG, BIG_GAMES, played, set_limits
from test_webhooks import create_webhook, deliveries

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance

__all__ = ["datagen"]  # the fixture


async def sent(instance: Instance) -> list[dict]:
    """What the webhooks receive in one pass of the background task."""
    before = len(instance.webhooks.requests)
    await instance.deliver_webhooks()
    return [received.json() for received in instance.webhooks.requests[before:]]


async def test_a_new_datagen_run_is_sent_with_its_snapshot(datagen: Instance) -> None:
    hook = await create_webhook(datagen)

    run = await create_run(datagen.client)

    [envelope] = await sent(datagen)
    assert envelope["type"] == "datagen_run.created"
    assert envelope["data"] == {
        "run": {**run, "actions": []},
        "url": f"http://plyforge.test/datagen/{run['id']}",
    }
    assert len(await deliveries(datagen, hook["id"])) == 1


async def test_a_datagen_runs_life_is_sent_as_it_happens(datagen: Instance) -> None:
    """Started at its first Chunk only, paused and resumed by someone, who is named, and
    finished once its positions reach the target."""
    # Each Chunk holds 484 positions.
    run = await create_run(datagen.client, games_per_chunk=3, target_positions=1000)
    await create_webhook(datagen)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        leased = await sent(datagen)
        await send_chunk(worker, batch, 0, THREE_GAMES)
        [started] = await sent(datagen)
        await act(datagen.client, run, "pause")
        [paused] = await sent(datagen)
        await act(datagen.client, run, "resume")
        [resumed] = await sent(datagen)
        await send_chunk(worker, batch, 1, THREE_GAMES)
        second = await sent(datagen)
        await send_chunk(worker, batch, 2, THREE_GAMES)
        [finished] = await sent(datagen)

    assert leased == second == []
    assert started["type"] == "datagen_run.started"
    assert (started["data"]["run"]["chunks"], started["data"]["run"]["positions"]) == (1, 484)
    assert paused["type"] == "datagen_run.paused"
    assert paused["data"]["run"]["state"] == "paused"
    assert (paused["data"]["by"], paused["data"]["reason"]) == ("ada", None)
    assert resumed["type"] == "datagen_run.resumed"
    assert (resumed["data"]["by"], resumed["data"]["run"]["state"]) == ("ada", "pending")
    assert finished["type"] == "datagen_run.finished"
    assert finished["data"]["run"]["state"] == "finished"
    assert finished["data"]["run"]["positions"] == 1452


async def test_a_run_resumed_before_its_first_chunk_is_sent_started_as_running(
    datagen: Instance,
) -> None:
    """Its worker never heard of the pause, so it is playing the run again, not waiting."""
    run = await create_run(datagen.client, games_per_chunk=3)
    await create_webhook(datagen, event_types=["datagen_run.started"])

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        await act(datagen.client, run, "pause")
        await act(datagen.client, run, "resume")
        await send_chunk(worker, batch, 0, THREE_GAMES)

    [started] = await sent(datagen)
    assert (started["data"]["run"]["state"], started["data"]["run"]["workers"]) == ("running", 1)


async def test_an_edit_that_lowers_the_target_to_what_a_run_has_sends_it_finished(
    datagen: Instance,
) -> None:
    run = await played(datagen)
    await create_webhook(datagen)

    await edit(datagen.client, run, target_positions=400)

    [finished] = await sent(datagen)
    assert finished["type"] == "datagen_run.finished"
    assert finished["data"]["run"]["target_positions"] == 400


@pytest.mark.parametrize(("action", "state"), [("finish", "finished"), ("cancel", "cancelled")])
async def test_someone_stopping_a_datagen_run_is_sent_with_who_and_how(
    datagen: Instance, action: str, state: str
) -> None:
    run = await create_run(datagen.client)
    await create_webhook(datagen)

    await act(datagen.client, run, action)

    [stopped] = await sent(datagen)
    assert stopped["type"] == "datagen_run.stopped"
    assert (stopped["data"]["by"], stopped["data"]["action"]) == ("ada", action)
    assert stopped["data"]["run"]["state"] == state


async def test_a_worker_blocked_from_a_datagen_run_is_sent_once_as_a_problem(
    datagen: Instance,
) -> None:
    """Redacted: the worker goes by its public name, and what it said went wrong stays out."""
    await create_run(datagen.client)
    await create_webhook(datagen)

    async with datagen_worker(datagen) as worker:
        name = f"ada · {worker.client.headers['X-Plyforge-Worker-Id'][:8]}"
        batch = await lease(worker)
        await send_failure(worker, batch, **CRASH)
        await send_failure(worker, batch, **CRASH)

    [problem] = await sent(datagen)
    data = problem["data"]
    assert problem["type"] == "datagen_run.problem"
    assert (data["problem"], data["worker"], data["reason"]) == (
        "worker_blocked",
        name,
        "datagen_failed",
    )
    [block] = data["run"]["blocks"]
    assert (block["worker"], block["detail"]) == (name, None)
    assert data["run"]["workers"] == 0


async def test_a_chunk_that_fails_the_checks_is_sent_as_a_problem(datagen: Instance) -> None:
    await create_run(datagen.client, games_per_chunk=3)
    await create_webhook(datagen)

    async with datagen_worker(datagen) as worker:
        await send_chunk(worker, await lease(worker), 0, b"")

    [problem] = await sent(datagen)
    assert problem["type"] == "datagen_run.problem"
    assert problem["data"]["reason"] == "chunk_invalid"


async def test_the_cap_pausing_datagen_runs_is_sent_with_its_reason(datagen: Instance) -> None:
    """Both a run it pauses as it is reached, and one created while at it."""
    await set_limits(datagen, training_data_cap_mb=1)
    ended = await played(datagen, BIG, BIG_GAMES)
    await act(datagen.client, ended, "finish")
    running = await create_run(datagen.client, games_per_chunk=BIG_GAMES)
    await create_webhook(datagen, event_types=["datagen_run.paused"])

    async with datagen_worker(datagen) as worker:
        await send_chunk(worker, await lease(worker), 0, BIG)
    [paused] = await sent(datagen)
    late = await create_run(datagen.client)
    [paused_at_once] = await sent(datagen)

    for envelope, run in ((paused, running), (paused_at_once, late)):
        data = envelope["data"]
        assert (data["run"]["id"], data["run"]["state"]) == (run["id"], "paused")
        assert (data["by"], data["reason"]) == (None, "training_data_cap")


async def test_filters_choose_which_webhooks_hear_of_a_datagen_run(
    datagen: Instance, stub_engine: StubEngineRepo
) -> None:
    """Its events and Engine filter leave a webhook out; the test-type filter is for tests
    only. A webhook with the events it chose before there were these hears nothing new."""
    await datagen.register_engine(stub_engine.url, name="Other")
    tests_only = await create_webhook(datagen, event_types=["test.created", "test.started"])
    other_only = await create_webhook(datagen, engines=["other"])
    matching = await create_webhook(datagen, engines=["stub"], test_types=["spsa"])

    await create_run(datagen.client)
    await sent(datagen)

    assert [
        len(await deliveries(datagen, h["id"])) for h in (tests_only, other_only, matching)
    ] == [
        0,
        0,
        1,
    ]


async def test_chat_messages_name_the_datagen_run(datagen: Instance) -> None:
    await set_limits(datagen, training_data_cap_mb=1)
    await create_webhook(datagen, format="discord")

    run = await create_run(datagen.client, games_per_chunk=2 * BIG_GAMES)
    said = await sent(datagen)
    async with datagen_worker(datagen) as worker:
        short_id = worker.client.headers["X-Plyforge-Worker-Id"][:8]
        batch = await lease(worker)
        await act(datagen.client, run, "pause")
        said += await sent(datagen)
        await act(datagen.client, run, "resume")
        said += await sent(datagen)
        await send_failure(worker, batch, **CRASH)
        said += await sent(datagen)
    async with datagen_worker(datagen) as worker:
        # Its first Chunk starts it, and reaches the cap.
        await send_chunk(worker, await lease(worker), 1, 2 * BIG)
        said += await sent(datagen)
    await act(datagen.client, run, "cancel")
    said += await sent(datagen)

    embeds = [embed for message in said for embed in message["embeds"]]
    assert {embed["url"] for embed in embeds} == {f"http://plyforge.test/datagen/{run['id']}"}
    name = f"Datagen run {run['id']} (stub): main"
    none = "0 of 1,000,000 positions"
    # 600 times the recording's 484.
    some = "290,400 of 1,000,000 positions"
    assert [(embed["title"], embed["description"]) for embed in embeds] == [
        (f"{name} created", "1,000,000 positions · by ada"),
        (f"{name} paused by ada", none),
        (f"{name} resumed by ada", none),
        (f"{name}: ada · {short_id} Blocked (datagen failed)", none),
        (f"{name} started", some),
        (f"{name} paused", f"Training data cap reached · {some}"),
        (f"{name} cancelled by ada", some),
    ]
