"""Lanes: which of a worker's free CPUs a Batch takes, and what the instance counts as
being played on them (ADR 0008).

An SPSA Batch takes one game's CPUs, so a worker holds one per Lane; any other takes
every CPU. Each worker here is a bare protocol client that says which of its CPUs are
free. `test_lane_worker.py` has the real worker's side.
"""

import uuid
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import pytest
from sqlalchemy import event
from test_spsa_perturbations import (
    LEASE,
    create_spsa_test,
    drawn_at,
    played,
    report_of,
)

from conftest import (
    PATCH_BENCH,
    draft,
    drawn_pairs,
    hello,
    race,
    raw_worker,
)
from plyforge.db import Database

if TYPE_CHECKING:
    from collections.abc import Iterable

    import httpx2
    from sqlalchemy import CursorResult
    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance, RawWorker, StartInstance

ITERATIONS = 1000
# At 10+0.1, 14 pairs a slot fill the default 15 minutes: seven Perturbations of two, so a
# Batch outlasts its first.
PAIRS_A_SLOT = 14
PAIRS_A_PERTURBATION = 2


def cpus(*numbers: int) -> dict[str, object]:
    """These CPUs, as a request names them free."""
    return {"threads": len(numbers), "cpu_list": list(numbers)}


def pinned(threads: int, ram_mb: int | None = None) -> dict[str, object]:
    """The hello of a worker that pins its games to CPUs 0 to `threads` - 1."""
    return hello(threads, cpu_list=list(range(threads)), ram_mb=ram_mb)


async def start(instance: Instance, stub_engine: StubEngineRepo) -> str:
    """Register the stub engine; returns a worker token."""
    await instance.register_stub_engine(stub_engine)
    return (await instance.new_worker_token())["token"]


async def _create(instance: Instance, body: dict[str, object]) -> int:
    created = await instance.client.post("/api/v1/tests", json=body)
    assert created.status_code == HTTPStatus.CREATED, created.text
    return created.json()["id"]


async def new_spsa_test(
    instance: Instance,
    iterations: int = ITERATIONS,
    pairs_per_perturbation: int = PAIRS_A_PERTURBATION,
    tc: str = "10+0.1",
    **settings: object,
) -> int:
    """`create_spsa_test` with defaults that suit Lanes; returns its ID."""
    return await create_spsa_test(
        instance.client, iterations, pairs_per_perturbation, tc=tc, **settings
    )


async def new_sprt(instance: Instance, **settings: object) -> int:
    revisions = {"engine": "stub", "dev_ref": "patch", "base_ref": "main"}
    return await _create(instance, draft({"type": "sprt", **revisions, "tc": "10+0.1", **settings}))


async def new_fixed_games_test(instance: Instance, **settings: object) -> int:
    revisions = {"engine": "stub", "dev_ref": "patch", "base_ref": "main"}
    return await _create(instance, draft({**revisions, "games": 2000, "tc": "10+0.1", **settings}))


async def lease(worker: RawWorker, *free: int) -> dict:
    """The Batch the worker is leased, and benches, with the CPUs `free`."""
    batch = await worker.request_batch(free=cpus(*free))
    assert batch is not None
    return batch


async def refusal(worker: RawWorker, *free: int) -> float:
    """How long the worker is told to wait when it gets no Batch for the CPUs `free`."""
    response = await worker.ask(cpus(*free))
    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()["batch"] is None
    return response.json()["retry_after"]


async def fill(worker: RawWorker, threads: int) -> list[dict]:
    """Lease Lanes of one CPU each until none of the worker's `threads` is free."""
    return [await lease(worker, *range(taken, threads)) for taken in range(threads)]


async def lease_counted(worker: RawWorker, threads: int, *playing: dict) -> dict:
    """The Batch a worker that can't pin is leased, and benches, with `threads` free
    while it plays the Batches `playing`."""
    batch = await worker.request_batch(
        free={"threads": threads, "cpu_list": None}, playing=[b["id"] for b in playing]
    )
    assert batch is not None
    return batch


async def finish(worker: RawWorker, batch: dict) -> dict:
    """Report an SPSA Batch's Perturbations as they come, until none is left; returns the
    last reply."""
    results = []
    upcoming = batch["perturbation"]
    while upcoming is not None:
        results.append((upcoming, played(upcoming)))
        response = await worker.report(batch["id"], **report_of(*results))
        assert response.status_code == HTTPStatus.OK, response.text
        upcoming = response.json()["perturbation"]
    return response.json()


async def get(instance: Instance, path: str) -> dict:
    response = await instance.client.get(f"/api/v1/{path}")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


def lanes(batches: Iterable[dict]) -> list[list[int]]:
    return [batch["lane"]["cpu_list"] for batch in batches]


async def test_an_spsa_batch_takes_one_slot_and_the_next_request_takes_another(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    test_id = await new_spsa_test(instance)

    async with raw_worker(instance, token, 2, hello_body=pinned(2)) as worker:
        first, second = await fill(worker, 2)

    assert lanes([first, second]) == [[0], [1]]
    assert [b["test_id"] for b in (first, second)] == [test_id] * 2
    assert [b["concurrency"] for b in (first, second)] == [1, 1]
    # Each is sized for its own slot, and no pair is in both.
    assert [(b["pair_start"], b["pair_count"]) for b in (first, second)] == [
        (0, PAIRS_A_SLOT),
        (PAIRS_A_SLOT, PAIRS_A_SLOT),
    ]


async def test_a_lane_covers_every_cpu_of_a_multi_threaded_game(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    await new_spsa_test(instance, threads=4)

    async with raw_worker(instance, token, 18, hello_body=pinned(18)) as worker:
        batches = [await lease(worker, *range(taken, 18)) for taken in range(0, 16, 4)]
        # Two CPUs are too few for a game, and stay idle.
        await refusal(worker, 16, 17)
        await finish(worker, batches[1])
        again = await lease(worker, 4, 5, 6, 7, 16, 17)

    assert lanes(batches) == [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11], [12, 13, 14, 15]]
    assert {b["concurrency"] for b in batches} == {1}
    assert lanes([again]) == [[4, 5, 6, 7]]


async def test_a_worker_that_cant_pin_is_leased_lanes_by_count(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    await new_spsa_test(instance, threads=2)

    async with raw_worker(instance, token, 4, hello_body=hello(4)) as worker:
        first = await lease_counted(worker, 4)
        second = await lease_counted(worker, 2, first)
        totals = await get(instance, "instance/totals")

    assert [b["lane"] for b in (first, second)] == [{"threads": 2, "cpu_list": None}] * 2
    assert totals["threads_busy"] == 4  # both Lanes


async def test_hash_caps_a_workers_lanes_at_its_slot_count(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    # 1024 MB leaves 819 for Hash: two games of 2 x 192 MB, whatever the CPUs.
    await new_spsa_test(instance, hash=192)

    async with raw_worker(instance, token, 4, hello_body=pinned(4, ram_mb=1024)) as worker:
        first = await lease(worker, 0, 1, 2, 3)
        second = await lease(worker, 1, 2, 3)
        await refusal(worker, 2, 3)
        await finish(worker, first)
        third = await lease(worker, 0, 2, 3)
        await refusal(worker, 2, 3)

    assert lanes([first, second, third]) == [[0], [1], [0]]


async def test_hash_caps_the_lanes_the_worker_says_it_plays(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """One Lane's lease runs out while it plays on, as when its reports don't get through.
    The instance counts one Lane, but the worker's memory still holds two."""
    token = await start(instance, stub_engine)
    await new_spsa_test(instance, hash=192)  # two games' Hash fits, as above

    async with raw_worker(instance, token, 4, hello_body=pinned(4, ram_mb=1024)) as worker:
        await lease(worker, 0, 1, 2, 3)
        second = await lease(worker, 1, 2, 3)
        instance.clock.advance(LEASE / 2)
        await worker.report(second["id"], **report_of())
        instance.clock.advance(LEASE / 2)
        totals = await get(instance, "instance/totals")
        await refusal(worker, 2, 3)

    assert totals["threads_busy"] == 1


async def test_other_batches_take_every_slot(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    await new_sprt(instance, dev_threads=2, base_threads=2)

    async with raw_worker(instance, token, 5, hello_body=pinned(5)) as worker:
        batch = await lease(worker, 0, 1, 2, 3, 4)
        totals = await get(instance, "instance/totals")

    # The odd CPU stays idle, but is the Lane's.
    assert lanes([batch]) == [[0, 1, 2, 3, 4]]
    assert batch["concurrency"] == 2  # two games of two threads
    assert totals["threads_busy"] == 4  # two games of two


async def test_a_free_lane_waits_for_the_others_before_another_test(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    spsa_id = await new_spsa_test(instance)

    async with raw_worker(instance, token, 2, hello_body=pinned(2)) as worker:
        first, second = await fill(worker, 2)
        urgent = await new_fixed_games_test(instance, priority=1)
        await finish(worker, first)
        # Neither the urgent test, as a Lane still plays, nor more of its own.
        wait = await refusal(worker, 0)
        await finish(worker, second)
        # The instance counts nothing as played, but the worker says a Lane is.
        await refusal(worker, 0)
        moved = await lease(worker, 0, 1)

    assert 0 < wait < 60  # soon
    assert (first["test_id"], moved["test_id"]) == (spsa_id, urgent)
    assert (lanes([moved]), moved["concurrency"]) == ([[0, 1]], 2)


async def test_live_threads_and_eta_count_every_lane(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    test_id = await new_spsa_test(instance, threads=2)

    async with raw_worker(instance, token, 6, hello_body=pinned(6)) as worker:
        etas = []
        for taken in (0, 2, 4):
            await lease(worker, *range(taken, 6))
            etas.append((await get(instance, f"tests/{test_id}"))["eta_seconds"])
        test = await get(instance, f"tests/{test_id}")
        totals = await get(instance, "instance/totals")
        workers = await get(instance, "workers/totals")
        [row] = (await get(instance, "workers"))["items"]

    # A pair takes 64 s nominally on one slot.
    assert etas == pytest.approx([64 * ITERATIONS / slots for slots in (1, 2, 3)])
    assert test["workers"] == 1
    assert (totals["workers_playing"], totals["threads_busy"]) == (1, 6)
    assert totals["games_per_minute"] == pytest.approx(3 * 2 * 60 / 64)
    assert (workers["playing"], workers["threads_busy"]) == (1, 6)
    assert row["current_test"]["id"] == test_id


async def test_the_workers_pages_show_every_lanes_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    test_id = await new_spsa_test(instance, threads=2)
    worker_id = uuid.uuid4()

    async with raw_worker(instance, token, 6, worker_id, hello_body=pinned(6)) as worker:
        leased_at = instance.clock.now()
        batches = [await lease(worker, *range(taken, 6)) for taken in (0, 2, 4)]
        instance.clock.advance(timedelta(minutes=3))
        upcoming = batches[1]["perturbation"]
        await worker.report(batches[1]["id"], **report_of((upcoming, played(upcoming))))
        [row] = (await get(instance, "workers"))["items"]
        page = await get(instance, f"workers/{worker_id}")

    assert (row["current_test"]["id"], row["live_batch_count"]) == (test_id, 3)
    assert page["live_batch_count"] == len(batches)
    playing = page["live_batches"]
    assert [b["id"] for b in playing] == [b["id"] for b in batches]
    assert {b["test"]["id"] for b in playing} == {test_id}
    assert [(b["slots"], b["threads"], b["cpu_list"]) for b in playing] == [
        (1, 2, [0, 1]),
        (1, 2, [2, 3]),
        (1, 2, [4, 5]),
    ]
    pairs = upcoming["pair_count"]
    assert [(b["finished_pairs"], b["draws"]) for b in playing] == [
        (0, 0),
        (pairs, 2 * pairs),
        (0, 0),
    ]
    assert [b["pairs"] for b in playing] == [b["pair_count"] for b in batches]
    # The report extended its own Batch's lease only.
    assert [datetime.fromisoformat(b["lease_expires_at"]) for b in playing] == [
        leased_at + LEASE,
        leased_at + timedelta(minutes=3) + LEASE,
        leased_at + LEASE,
    ]
    # They join the history once played.
    assert page["batches"] == []


async def test_the_worker_page_keeps_a_lanes_place_and_lists_what_it_played(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    await new_spsa_test(instance)
    worker_id = uuid.uuid4()

    async with raw_worker(instance, token, 3, worker_id, hello_body=pinned(3)) as worker:
        first, second, third = await fill(worker, 3)
        instance.clock.advance(timedelta(minutes=3))
        for batch in (second, first):
            await finish(worker, batch)
        again = await lease(worker, 0, 1)
        page = await get(instance, f"workers/{worker_id}")

    assert [(b["id"], b["cpu_list"]) for b in page["live_batches"]] == [
        (again["id"], [0]),
        (third["id"], [2]),
    ]
    assert [(b["id"], b["status"]) for b in page["batches"]] == [
        (second["id"], "finished"),
        (first["id"], "finished"),
    ]
    # Both Lanes' games count, and each its own slot's time, though they overlapped.
    games = 2 * (first["pair_count"] + second["pair_count"])
    contribution = page["contribution"]
    assert [contribution[k] for k in ("games", "games_7d", "games_30d")] == [games] * 3
    assert contribution["games_per_day"][-1] == games
    assert contribution["cpu_hours"] == pytest.approx(2 * 3 / 60)


async def test_an_offline_worker_still_shows_the_batches_it_holds(
    start_instance: StartInstance, stub_engine: StubEngineRepo
) -> None:
    worker_id = uuid.uuid4()
    async with start_instance() as instance:
        token = await start(instance, stub_engine)
        test_id = await new_spsa_test(instance)
        async with raw_worker(instance, token, 2, worker_id, hello_body=pinned(2)) as worker:
            batches = await fill(worker, 2)
        cookie = instance.client.cookies["plyforge_session"]
        instance.clock.advance(4 * LEASE)

    # The restart extends the leases that ran out while the instance was down.
    async with start_instance() as instance:
        instance.client.cookies["plyforge_session"] = cookie
        [row] = (await get(instance, "workers?section=offline"))["items"]
        page = await get(instance, f"workers/{worker_id}")

    assert (row["state"], row["live_batch_count"]) == ("offline", 2)
    assert row["current_test"]["id"] == test_id
    assert [b["id"] for b in page["live_batches"]] == [b["id"] for b in batches]
    assert page["batches"] == []


async def test_a_worker_naming_a_batch_on_cpus_it_calls_free_stays_on_its_test(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """No real worker does this, but one test at a time holds for any client."""
    token = await start(instance, stub_engine)
    await new_spsa_test(instance)

    async with raw_worker(instance, token, 2, hello_body=pinned(2)) as worker:
        first = await lease(worker, 0, 1)
        fixed_id = await new_fixed_games_test(instance, priority=1)
        refused = await worker.ask(cpus(0, 1), playing=[first["id"]])
        # Once it names none, it left that Batch and may move on.
        moved = await lease(worker, 0, 1)

    assert refused.json()["batch"] is None, refused.text
    assert moved["test_id"] == fixed_id


async def test_a_superseded_batch_is_history_not_playing(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    await new_spsa_test(instance)
    worker_id = uuid.uuid4()

    async with raw_worker(instance, token, 2, worker_id, hello_body=pinned(2)) as worker:
        left = await fill(worker, 2)
        await worker.restart()
        playing = await lease(worker, 0, 1)
        page = await get(instance, f"workers/{worker_id}")
        instance.clock.advance(LEASE)
        later = await get(instance, f"workers/{worker_id}")

    assert [b["id"] for b in page["live_batches"]] == [playing["id"]]
    assert [(b["id"], b["status"]) for b in page["batches"]] == [
        (b["id"], "superseded") for b in reversed(left)
    ]
    assert {b["status"] for b in later["batches"]} == {"expired"}


async def test_overlapping_lanes_are_sized_from_their_pace_per_slot(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    await new_spsa_test(instance, pairs_per_perturbation=1, tc="D=10")

    async with raw_worker(instance, token, 2, hello_body=pinned(2)) as worker:
        batches = await fill(worker, 2)
        instance.clock.advance(timedelta(minutes=2))
        for batch in batches:
            await finish(worker, batch)
        again = await lease(worker, 0, 1)

    # A nominal pair takes 240 s, so 3 fill 15 minutes.
    assert [b["pair_count"] for b in batches] == [3, 3]
    # 3 pairs in 120 s on each of two slots, and a nominal round of one: 7 in 480
    # slot-seconds, 13.1 in 15 minutes. The Lanes' time overlaps, but isn't one slot's.
    assert again["pair_count"] == 13  # worked out above


async def test_fairness_counts_an_spsa_lane_at_its_games_threads(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """The SPSA test's worker has 8 threads but plays one Lane of 4, so another worker
    joins that test, where 8 threads would send it to the other one."""
    token = await start(instance, stub_engine)
    spsa_id = await new_spsa_test(instance, threads=4)
    async with (
        raw_worker(instance, token, 8, hello_body=pinned(8)) as lanes_worker,
        raw_worker(instance, token, 4, hello_body=pinned(4)) as whole,
        raw_worker(instance, token, 4, hello_body=pinned(4)) as joining,
        raw_worker(instance, token, 4, hello_body=pinned(4)) as last,
    ):
        await lease(lanes_worker, *range(8))
        fixed_id = await new_fixed_games_test(instance, dev_threads=3, base_threads=3)
        # A full-worker Lane counts all 4 threads, not the 3 its game uses: as many as the
        # SPSA Lane, and a tie goes to the older test.
        assert (await lease(whole, *range(4)))["test_id"] == fixed_id
        assert (await lease(joining, *range(4)))["test_id"] == spsa_id
        # Now 8 threads play the SPSA test, on a Lane each of two workers.
        assert (await lease(last, *range(4)))["test_id"] == fixed_id


async def test_a_restart_supersedes_every_lanes_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    test_id = await new_spsa_test(instance)
    fixed_id = await new_fixed_games_test(instance)
    worker_id = uuid.uuid4()

    async with raw_worker(instance, token, 3, worker_id, hello_body=pinned(3)) as worker:
        await fill(worker, 3)
        await worker.restart()
        first = await lease(worker, 0, 1, 2)
        one = await get(instance, "instance/totals")
        await lease(worker, 1, 2)
        await lease(worker, 2)
        every = await get(instance, "instance/totals")
        # It restarts again, and goes to another test: none of its Lanes counts there.
        await instance.client.patch(f"/api/v1/tests/{fixed_id}", json={"priority": 1})
        await worker.restart()
        moved = await lease(worker, 0, 1, 2)
        left = await get(instance, f"tests/{test_id}")

    assert first["test_id"] == test_id
    assert one["threads_busy"] == 1
    assert every["threads_busy"] == 3  # a CPU each
    assert moved["test_id"] == fixed_id
    assert (left["workers"], left["eta_seconds"]) == (0, None)


async def test_a_lease_whose_reply_was_lost_is_superseded_by_the_next_on_its_lane(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    await new_spsa_test(instance)

    async with raw_worker(instance, token, 2, hello_body=pinned(2)) as worker:
        await fill(worker, 2)
        # It never heard of the second, so its CPU is still free.
        again = await lease(worker, 1)
        totals = await get(instance, "instance/totals")

    assert lanes([again]) == [[1]]
    assert totals["threads_busy"] == 2  # a CPU each


async def test_a_lost_lease_of_a_worker_that_cant_pin_leaves_its_playing_batch_counted(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    await new_spsa_test(instance)

    async with raw_worker(instance, token, 4, hello_body=hello(4)) as worker:
        playing = await lease_counted(worker, 4)
        # It never heard of the second, so it asks for the same three CPUs again.
        await lease_counted(worker, 3, playing)
        await lease_counted(worker, 3, playing)
        both = await get(instance, "instance/totals")
        await finish(worker, playing)
        one = await get(instance, "instance/totals")

    assert (both["threads_busy"], one["threads_busy"]) == (2, 1)


async def test_a_worker_that_cant_pin_drops_a_failed_batch_and_keeps_the_newer_one_playing(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """The older Lane's fastchess fails, and its CPU is leased again while the newer plays."""
    token = await start(instance, stub_engine)
    await new_spsa_test(instance)

    async with raw_worker(instance, token, 2, hello_body=hello(2)) as worker:
        failed = await lease_counted(worker, 2)
        playing = await lease_counted(worker, 1, failed)
        replacement = await lease_counted(worker, 1, playing)
        instance.clock.advance(LEASE / 2)
        for batch in (playing, replacement):
            await worker.report(batch["id"], **report_of())
        instance.clock.advance(LEASE / 2)  # the failed Batch's lease runs out
        totals = await get(instance, "instance/totals")
        await finish(worker, replacement)
        # The other Lane still plays, so its test goes on.
        again = await lease_counted(worker, 1, playing)

    assert totals["threads_busy"] == 2  # a CPU each
    assert again["test_id"] == playing["test_id"]


@pytest.mark.parametrize("how", ["pause", "disable", "build failure", "time losses"])
async def test_a_stop_ends_every_lanes_batch(
    instance: Instance, stub_engine: StubEngineRepo, how: str
) -> None:
    token = await start(instance, stub_engine)
    # Perturbations of 128 games: enough of them for time losses to count.
    test_id = await new_spsa_test(instance, tc="1+0.01", pairs_per_perturbation=64)
    worker_id = uuid.uuid4()

    async with (
        raw_worker(instance, token, 2, worker_id, hello_body=pinned(2)) as worker,
        raw_worker(instance, token, 1, hello_body=pinned(1)) as other,
    ):
        first, second = await fill(worker, 2)
        if how == "build failure":
            reply = await worker.client.post(
                f"/worker/batch/{first['id']}/failure",
                json={"failed": "dev", "error": "make exited with 2", "log": ""},
            )
            # The other Lane waited for the same build, so it fails too: one Block.
            await worker.client.post(
                f"/worker/batch/{second['id']}/failure",
                json={"failed": "dev", "error": "make exited with 2", "log": ""},
            )
        elif how == "time losses":
            lost = first["perturbation"]
            report = report_of((lost, played(lost, lost_pairs=64)))
            reply = await worker.report(first["id"], **report, endings={"time_forfeit": 128})
        else:
            target = f"tests/{test_id}" if how == "pause" else f"workers/{worker_id}"
            body = {"reason": "flaky RAM"} if how == "disable" else None
            await instance.client.post(f"/api/v1/{target}/{how}", json=body)
            reply = await worker.report(first["id"], **report_of())
        assert reply.json()["action"] == "stop", reply.text
        late = await worker.report(second["id"], **report_of())
        test = await get(instance, f"tests/{test_id}")
        history = await get(instance, f"tests/{test_id}/audit")
        if how == "pause":
            await instance.client.post(f"/api/v1/tests/{test_id}/resume")
        reissued = await lease(other, 0)

    assert late.json()["type"] == "lease-expired"
    assert test["workers"] == 0
    # Every pair of both not yet played went back at once.
    assert reissued["pair_start"] == (64 if how == "time losses" else 0)
    blocked = [e for e in history["items"] if e["action"] == "test.worker_blocked"]
    assert len(blocked) == (1 if how in {"build failure", "time losses"} else 0)


async def test_a_closed_test_stops_every_lane_at_its_next_report(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    test_id = await new_spsa_test(instance)

    async with raw_worker(instance, token, 2, hello_body=pinned(2)) as worker:
        batches = await fill(worker, 2)
        await instance.client.post(f"/api/v1/tests/{test_id}/cancel")
        replies = [
            await worker.report(
                b["id"], **report_of((b["perturbation"], played(b["perturbation"])))
            )
            for b in batches
        ]
        test = await get(instance, f"tests/{test_id}")

    # Each Lane's last report is taken.
    assert [r.json()["action"] for r in replies] == ["stop", "stop"]
    assert test["results"]["games"] == sum(2 * b["perturbation"]["pair_count"] for b in batches)


async def test_each_lanes_bench_updates_the_speed_of_its_own_slot(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await start(instance, stub_engine)
    await new_spsa_test(instance)
    worker_id = uuid.uuid4()

    async def bench(batch: dict, nps: float) -> None:
        side = {"nodes": [PATCH_BENCH], "nps": [nps]}  # both sides play the same Revision
        reply = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={"dev": side, "base": side},
        )
        assert reply.json()["action"] == "play", reply.text

    async def speeds() -> list[float]:
        page = await get(instance, f"workers/{worker_id}")
        return [slot["nps"] for slot in page["slot_speeds"]["slots"]]

    async with raw_worker(instance, token, 2, worker_id, hello_body=pinned(2)) as worker:
        for free, nps in [((0, 1), 1e6), ((1,), 2e6)]:
            batch = await worker.request_batch(bench=False, free=cpus(*free))
            assert batch is not None
            await bench(batch, nps)
        assert await speeds() == [1e6, 2e6]

        again = await worker.request_batch(bench=False, free=cpus(0))
        assert again is not None
        await bench(again, 3e6)
        assert await speeds() == [3e6, 2e6]


async def test_a_request_for_cpus_the_worker_never_named_asks_for_a_hello(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, 2, hello_body=pinned(2)) as worker:
        unknown = await worker.ask(cpus(0, 7))
        unnamed = await worker.ask({"threads": 2, "cpu_list": None}, playing=[])

    for response in (unknown, unnamed):
        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["type"] == "hello-required"


async def test_a_worker_alternating_between_sprt_and_spsa_plays_the_sprt_as_before(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """The SPRT's Batches are those a worker got before there were Lanes: every slot,
    sized from its pace on that test alone, with a bench per slot."""
    token = await start(instance, stub_engine)
    spsa_id = await new_spsa_test(instance)
    sprt_id = await new_sprt(instance, priority=1)

    async def prefer(priority: int) -> None:
        saved = await instance.client.patch(f"/api/v1/tests/{sprt_id}", json={"priority": priority})
        assert saved.is_success, saved.text

    async with raw_worker(instance, token, 4, hello_body=pinned(4)) as worker:
        first = await worker.request_batch(bench=False)
        assert first is not None
        one_slot = {"nodes": [0], "nps": [2e6]}
        refused = await worker.client.post(
            f"/worker/batch/{first['id']}/bench", json={"dev": one_slot, "base": one_slot}
        )
        first = await lease(worker, 0, 1, 2, 3)
        await prefer(-1)
        instance.clock.advance(timedelta(seconds=280))
        start_, count = first["pair_start"], first["pair_count"]
        await worker.report(first["id"], **drawn_pairs(f"{start_}-{start_ + count - 1}", count))
        tuned = await fill(worker, 4)
        await prefer(1)
        for i, batch in enumerate(tuned):
            await finish(worker, batch)
            if i < len(tuned) - 1:
                await refusal(worker, *range(i + 1))
        second = await lease(worker, 0, 1, 2, 3)

    assert refused.json()["type"] == "bench-invalid"
    assert [first["test_id"], second["test_id"]] == [sprt_id] * 2
    assert {b["test_id"] for b in tuned} == {spsa_id}
    assert [b["concurrency"] for b in (first, second)] == [4, 4]
    assert [b["tc"] for b in (first, second)] == ["10+0.1"] * 2
    assert count == 4 * PAIRS_A_SLOT
    # 56 pairs in 280 s on 4 slots and a nominal round of 4 in 64 s: 60 pairs in 1376
    # slot-seconds is 39.2 a slot in 15 minutes. It goes on after the first's pairs.
    assert (second["pair_start"], second["pair_count"]) == (start_ + count, 4 * 39)


async def test_two_lanes_asking_at_once_never_over_lease(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """One Lane plays, and memory allows one more. Two requests for it, held up at the
    test's lock and the offers' turn, leave one Batch counted: the later supersedes the
    earlier's, and takes the pairs after it."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        token = await start(instance, stub_engine)
        await new_spsa_test(instance, hash=192)
        async with raw_worker(instance, token, 3, hello_body=pinned(3, ram_mb=1024)) as worker:
            await lease(worker, 0, 1, 2)
            replies = await race(
                own_database,
                "SELECT 1 FROM tests FOR UPDATE",
                lambda: worker.ask(cpus(1, 2)),
                lambda: worker.ask(cpus(1, 2)),
                at="SELECT tests.id, tests.type",
            )
            totals = await get(instance, "instance/totals")

    offers = [reply.json()["batch"] for reply in replies]
    assert lanes(offers) == [[1], [1]]
    assert {batch["pair_start"] for batch in offers} == {PAIRS_A_SLOT, 2 * PAIRS_A_SLOT}
    assert totals["threads_busy"] == 2  # a CPU each


async def test_a_report_and_a_lease_of_one_worker_at_once_draw_in_order(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """One Lane reports while another asks: neither deadlocks on the worker's row, and
    the lease draws after the report's result."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        token = await start(instance, stub_engine)
        await new_spsa_test(instance)
        async with raw_worker(instance, token, 2, hello_body=pinned(2)) as worker:
            first = await lease(worker, 0, 1)
            one = first["perturbation"]
            with anyio.fail_after(20):
                reported, leased = await race(
                    own_database,
                    "SELECT 1 FROM tests FOR UPDATE",
                    lambda: worker.report(first["id"], **report_of((one, played(one)))),
                    lambda: worker.ask(cpus(1)),
                    at="SELECT tests.id, tests.type",
                )

    assert reported.status_code == HTTPStatus.OK, reported.text
    assert leased.status_code == HTTPStatus.OK, leased.text
    following, other = (
        reported.json()["perturbation"],
        leased.json()["batch"]["perturbation"],
    )
    # Two pairs applied, all drawn: both follow them, at k = 3.
    drawn_at(following, k=3)
    drawn_at(other, k=3)


async def test_a_lease_waiting_on_the_report_that_blocks_its_worker_gets_nothing(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        token = await start(instance, stub_engine)
        await new_spsa_test(instance)
        async with raw_worker(instance, token, 2, hello_body=pinned(2)) as worker:
            first = await lease(worker, 0, 1)
            failure = {"failed": "dev", "error": "make exited with 2", "log": ""}
            _, offer = await race(
                own_database,
                "SELECT 1 FROM tests FOR UPDATE",
                lambda: worker.client.post(f"/worker/batch/{first['id']}/failure", json=failure),
                lambda: worker.ask(cpus(1)),
                at="SELECT tests.id, tests.type",
            )

    assert offer.json()["batch"] is None, offer.text


@pytest.mark.parametrize("change", ["a Batch goes live", "the test is deleted"])
async def test_the_worker_page_survives_a_change_while_it_is_read(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo, change: str
) -> None:
    """Each query of the page sees what was committed before it. The change commits once
    the live Batches are read: before the history, or before their test's names."""
    locked, at, statement = {
        "a Batch goes live": (
            "test_blocks",
            "FROM test_blocks",
            "UPDATE batches SET superseded = false",
        ),
        "the test is deleted": ("spsa_states", "engines_1.slug", "DELETE FROM tests"),
    }[change]
    worker_id = uuid.uuid4()
    async with start_instance(database=Database.connect(own_database)) as instance:
        token = await start(instance, stub_engine)
        await new_spsa_test(instance)
        async with raw_worker(instance, token, 2, worker_id, hello_body=pinned(2)) as worker:
            await lease(worker, 0, 1)
            await worker.restart()
            playing = await lease(worker, 0, 1)
            page, _ = await race(
                own_database,
                f"LOCK TABLE {locked} IN ACCESS EXCLUSIVE MODE; {statement}",
                lambda: instance.client.get(f"/api/v1/workers/{worker_id}"),
                lambda: instance.client.get("/api/v1/me"),
                at=at,
            )

    assert page.status_code == HTTPStatus.OK, page.text
    # A Batch that went live since is on the next page read, never in the history as over.
    assert page.json()["batches"] == []
    shown = [b["id"] for b in page.json()["live_batches"]]
    assert shown == ([playing["id"]] if change == "a Batch goes live" else [])


async def test_a_lease_waiting_while_its_worker_is_disabled_gets_nothing(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    worker_id = uuid.uuid4()
    async with start_instance(database=Database.connect(own_database)) as instance:
        token = await start(instance, stub_engine)
        await new_spsa_test(instance)
        async with raw_worker(instance, token, 2, worker_id, hello_body=pinned(2)) as worker:
            await lease(worker, 0, 1)
            offer, disabled = await race(
                own_database,
                "SELECT 1 FROM tests FOR UPDATE",
                lambda: worker.ask(cpus(1)),
                lambda: instance.client.post(
                    f"/api/v1/workers/{worker_id}/disable", json={"reason": "flaky RAM"}
                ),
                at="SELECT tests.id, tests.type",
            )

    assert disabled.is_success, disabled.text
    assert offer.json()["batch"] is None, offer.text
    assert offer.json()["disabled"]["reason"] == "flaky RAM"


async def test_a_lane_reads_no_more_rows_however_many_batches_the_test_has_had(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    """Every Lane's calls take turns on their test, so calls that slowed down as it went on
    would in time leave no database connection for anything else (ADR 0009)."""
    token = await start(instance, stub_engine)
    await new_spsa_test(instance)
    read = 0

    def count(  # what SQLAlchemy passes
        _connection: object,
        _clause: object,
        _many: object,
        _params: object,
        _options: object,
        result: CursorResult,
    ) -> None:
        nonlocal read
        read += max(result.rowcount, 0)

    event.listen(connection.sync_connection, "after_execute", count)
    reads = []
    async with raw_worker(instance, token, 1, hello_body=pinned(1)) as worker:
        for _ in range(6):
            read = 0
            batch = await lease(worker, 0)
            results = []
            upcoming = batch["perturbation"]
            while upcoming is not None:
                # At the nominal pace of 64 seconds a pair, so its Batches keep their size.
                instance.clock.advance(timedelta(seconds=64 * upcoming["pair_count"]))
                results.append((upcoming, played(upcoming)))
                response = await worker.report(batch["id"], **report_of(*results))
                assert response.status_code == HTTPStatus.OK, response.text
                upcoming = response.json()["perturbation"]
            reads.append(read)

    # The first has less to read: no history point, and no earlier Batch.
    assert reads[0] > 0
    assert len(set(reads[1:])) == 1, reads


async def test_every_event_of_two_lanes_reporting_at_once_matches_its_statistics(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        token = await start(instance, stub_engine)
        test_id = await new_spsa_test(instance)
        async with (
            raw_worker(instance, token, 2, hello_body=pinned(2)) as worker,
            instance.events(f"/api/v1/tests/{test_id}/events") as stream,
        ):
            first, second = await lease(worker, 0, 1), await lease(worker, 1)
            for _ in range(4):  # each lease's and each bench's event
                await stream.next_event()

            async def finish_one(batch: dict) -> httpx2.Response:
                perturbation = batch["perturbation"]
                return await worker.report(
                    batch["id"], **report_of((perturbation, played(perturbation)))
                )

            replies = await race(
                own_database,
                "SELECT 1 FROM tests FOR UPDATE",
                lambda: finish_one(first),
                lambda: finish_one(second),
                at="SELECT tests.id, tests.type",
            )
            assert all(reply.is_success for reply in replies)
            events = [await stream.next_event() for _ in replies]

    for told in events:
        test = told["test"]
        pairs = sum(test["results"]["pentanomial"])
        assert test["spsa_progress"]["iterations"] == pairs
        assert test["stats"] is not None
        assert (test["stats"]["pairs"], told["point"]["pairs"]) == (pairs, pairs)
    assert sum(events[-1]["test"]["results"]["pentanomial"]) == 2 * PAIRS_A_PERTURBATION


async def test_no_event_shows_a_batch_another_report_finished_as_still_played(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """A report sent again beside a later one, as after a lost reply."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        token = await start(instance, stub_engine)
        test_id = await new_fixed_games_test(instance)
        async with (
            raw_worker(instance, token, 1, hello_body=pinned(1)) as worker,
            instance.events(f"/api/v1/tests/{test_id}/events") as stream,
        ):
            batch = await lease(worker, 0)
            for _ in range(2):  # the lease's and the bench's event
                await stream.next_event()
            replies = await race(
                own_database,
                "SELECT 1 FROM tests FOR UPDATE",
                lambda: worker.report(batch["id"], **drawn_pairs("0", 1)),
                lambda: worker.report(batch["id"], **drawn_pairs("0-13", 14)),
                at="SELECT tests.id, tests.type",
            )
            assert all(reply.is_success for reply in replies)
            events = [(await stream.next_event())["test"] for _ in replies]

    assert batch["pair_count"] == PAIRS_A_SLOT
    for test in events:
        finished = sum(test["results"]["pentanomial"]) == PAIRS_A_SLOT
        assert test["workers"] == (0 if finished else 1)
    assert events[-1]["workers"] == 0
