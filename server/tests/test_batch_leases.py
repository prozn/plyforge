"""Batches: sizing, leases, expiry and reissue, idempotent reports and restarts.

Each worker here is a bare protocol client, so a test decides exactly when a worker
reports and when it goes quiet. A worker that stops reporting has died.
"""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from conftest import draft, drawn_pairs, raw_worker, setup_test

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartInstance

LEASE = timedelta(minutes=5)
THREADS = 4


async def test_a_batch_fills_the_batch_length_with_whole_pairs_per_slot(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=2000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()

    # 10+0.1 is about 16 s of clock per side, so 64 s a pair: 14 pairs per slot fill
    # the default 15 minutes.
    assert batch is not None
    assert batch["concurrency"] == THREADS
    assert batch["pair_count"] == 14 * THREADS


async def test_a_slow_time_control_still_gives_every_slot_a_pair(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=2000, tc="600+6")

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()

    assert batch is not None
    assert batch["pair_count"] == THREADS


async def test_a_pace_that_fills_the_batch_exactly_gives_every_whole_pair(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=2000, tc="MT=50")

    async with raw_worker(instance, token, threads=13) as worker:
        batch = await worker.request_batch()

    # 50 ms a move over 60 moves a side is 12 s a pair: exactly 75 pairs a slot fill the
    # default 15 minutes, with none lost to rounding.
    assert batch is not None
    assert batch["pair_count"] == 75 * 13


async def test_a_workers_next_batch_is_sized_from_its_measured_pace(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Stands for every time control: each is sized from the same measured pace."""
    _, token = await setup_test(instance, stub_engine, games=2000, tc="D=10")

    async with raw_worker(instance, token, threads=THREADS) as worker:
        first = await worker.request_batch()
        assert first is not None
        instance.clock.advance(timedelta(minutes=2))
        await worker.report(first["id"], **drawn_pairs("0-11", 12))
        second = await worker.request_batch()

    # A fixed depth's nominal 240 s a pair gives 3 pairs a slot in 15 minutes.
    assert first["pair_count"] == 3 * THREADS
    # 12 pairs in 120 s, with one round of 4 nominal pairs as the prior, is 16 pairs in
    # 360 s: 40 pairs in 15 minutes, 10 a slot.
    assert second is not None
    assert second["pair_count"] == 10 * THREADS


async def get_eta(instance: Instance, test_id: int) -> float | None:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()["eta_seconds"]


async def test_a_worker_on_the_same_slots_keeps_its_batch_sizes_and_eta(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Pace per slot-second gives the numbers a worker's whole pace gave while its slot
    count stays the same."""
    test_id, token = await setup_test(instance, stub_engine, games=2000, tc="D=10")

    async with raw_worker(instance, token, threads=THREADS) as worker:
        first = await worker.request_batch()
        assert first is not None
        instance.clock.advance(timedelta(minutes=2))
        await worker.report(first["id"], **drawn_pairs("0-11", 12))
        second = await worker.request_batch()
        assert second is not None
        leased = await get_eta(instance, test_id)
        instance.clock.advance(timedelta(minutes=4))
        await worker.report(second["id"], **drawn_pairs("12-31", 20))
        reported = await get_eta(instance, test_id)
        third = await worker.request_batch()

    # 12 pairs in 120 s plus a nominal round of 4 pairs in 240 s: 16 pairs in 360 s.
    assert second["pair_count"] == 10 * THREADS
    # 988 pairs left at 16 pairs in 360 s.
    assert leased == pytest.approx(22_230)
    # 968 pairs left at 32 + 4 pairs in 360 + 240 s.
    assert reported == pytest.approx(16_133.33, abs=0.01)
    # 36 pairs in 600 s is 54 pairs in 15 minutes: 13 whole pairs a slot.
    assert third is not None
    assert third["pair_count"] == 13 * THREADS


async def test_a_worker_back_on_fewer_slots_is_sized_from_its_pace_per_slot(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000, tc="D=10")
    worker_id = uuid.uuid4()

    async with raw_worker(instance, token, threads=THREADS, worker_id=worker_id) as before:
        first = await before.request_batch()
        assert first is not None
        instance.clock.advance(timedelta(minutes=2))
        await before.report(first["id"], **drawn_pairs("0-11", 12))
    # It restarts with half its cores.
    async with raw_worker(instance, token, threads=2, worker_id=worker_id) as after:
        second = await after.request_batch()
        eta = await get_eta(instance, test_id)

    # 12 pairs in 120 s on 4 slots is 480 slot-seconds; with a nominal round of 2 pairs
    # on its 2 slots, 2 x 240 slot-seconds, that is 14 pairs in 960 slot-seconds: 13.1
    # pairs a slot in 15 minutes.
    assert second is not None
    assert second["pair_count"] == 13 * 2
    # 988 pairs left at 2 x 14 / 960 pairs a second.
    assert eta == pytest.approx(33_874.29, abs=0.01)


async def test_a_fixed_games_test_is_never_handed_more_pairs_than_it_needs(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=6)

    async with (
        raw_worker(instance, token, threads=THREADS) as first,
        raw_worker(instance, token, threads=THREADS) as second,
    ):
        batch = await first.request_batch()
        nothing = await second.request_batch()

    assert batch is not None
    assert (batch["pair_start"], batch["pair_count"]) == (0, 3)
    assert nothing is None


async def results(instance: Instance, test_id: int) -> dict:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()["results"]


async def test_a_repeated_or_stale_report_never_changes_the_totals(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        replies = [
            await worker.report(batch["id"], **drawn_pairs("0-41,43,45", 44)),
            await worker.report(batch["id"], **drawn_pairs("0-41,43,45", 44)),
            await worker.report(batch["id"], **drawn_pairs("0-9", 10)),
        ]

    assert [r.status_code for r in replies] == [HTTPStatus.OK] * 3
    assert await results(instance, test_id) == {
        "games": 88,
        "wins": 0,
        "losses": 0,
        "draws": 88,
        "pentanomial": [0, 0, 44, 0, 0],
    }


async def test_a_report_must_count_pairs_inside_its_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        outside = await worker.report(batch["id"], **drawn_pairs("90-99", 10))
        miscounted = await worker.report(batch["id"], **drawn_pairs("0-9", 9))

    assert outside.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert outside.json()["type"] == "report-invalid"
    assert miscounted.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert miscounted.json()["type"] == "report-invalid"


async def test_an_expired_batch_is_reissued_with_its_pair_range_and_opening_seed(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=400)

    async with (
        raw_worker(instance, token, threads=THREADS) as dies,
        raw_worker(instance, token, threads=THREADS) as lives,
        raw_worker(instance, token, threads=THREADS) as later,
    ):
        lost = await dies.request_batch()
        kept = await lives.request_batch()
        assert lost is not None
        assert kept is not None
        instance.clock.advance(LEASE - timedelta(seconds=30))
        await lives.report(kept["id"], **drawn_pairs("", 0))
        instance.clock.advance(timedelta(seconds=31))
        reissued = await later.request_batch()

    assert reissued is not None
    assert (reissued["pair_start"], reissued["pair_count"]) == (0, lost["pair_count"])
    assert reissued["opening_seed"] == lost["opening_seed"] == kept["opening_seed"]
    assert reissued["id"] != lost["id"]


async def test_each_report_extends_the_lease(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=400)

    async with (
        raw_worker(instance, token, threads=THREADS) as worker,
        raw_worker(instance, token, threads=THREADS) as other,
    ):
        batch = await worker.request_batch()
        assert batch is not None
        for _ in range(3):
            instance.clock.advance(LEASE - timedelta(seconds=1))
            reply = await worker.report(batch["id"], **drawn_pairs("", 0))
            assert reply.status_code == HTTPStatus.OK, reply.text
            assert reply.json()["lease_seconds"] == LEASE.total_seconds()
        next_batch = await other.request_batch()

    assert next_batch is not None
    assert next_batch["pair_start"] == batch["pair_count"]


async def test_a_dead_workers_unfinished_pairs_return_and_its_late_report_is_refused(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=400)

    async with (
        raw_worker(instance, token, threads=THREADS) as dies,
        raw_worker(instance, token, threads=THREADS) as later,
    ):
        batch = await dies.request_batch()
        assert batch is not None
        await dies.report(batch["id"], **drawn_pairs("0-41,43,45", 44))
        instance.clock.advance(LEASE)
        pair_42 = await later.request_batch()
        pair_44 = await later.request_batch()
        rest = await later.request_batch()
        late = await dies.report(batch["id"], **drawn_pairs("0-49", 50))

    assert pair_42 is not None
    assert pair_44 is not None
    assert rest is not None
    # The unfinished pairs, lowest first: 42 and 44 alone, then from 46 on.
    assert [b["pair_start"] for b in (pair_42, pair_44, rest)] == [42, 44, 46]
    assert [b["pair_count"] for b in (pair_42, pair_44)] == [1, 1]
    assert late.status_code == HTTPStatus.GONE
    assert late.json()["type"] == "lease-expired"
    assert (await results(instance, test_id))["pentanomial"] == [0, 0, 44, 0, 0]


async def test_a_fixed_games_test_finishes_on_its_game_count_after_a_worker_dies(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    games = 8
    test_id, token = await setup_test(instance, stub_engine, games=games)

    async with (
        raw_worker(instance, token, threads=THREADS) as dies,
        raw_worker(instance, token, threads=THREADS) as later,
    ):
        first = await dies.request_batch()
        assert first is not None
        await dies.report(first["id"], **drawn_pairs("0-1", 2))
        assert await later.request_batch() is None
        instance.clock.advance(LEASE)
        second = await later.request_batch()
        assert second is not None
        done = await later.report(second["id"], **drawn_pairs("2-3", 2))
        late = await dies.report(first["id"], **drawn_pairs("0-3", 4))
        nothing = await later.request_batch()

    assert (second["pair_start"], second["pair_count"]) == (2, 2)
    assert done.json()["action"] == "stop"
    assert late.json()["type"] == "lease-expired"
    assert nothing is None
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert test["results"]["games"] == games  # exactly the games asked for


async def test_leases_that_ran_out_while_the_instance_was_down_are_extended_on_restart(
    start_instance: StartInstance, stub_engine: StubEngineRepo
) -> None:
    died, survived = uuid.uuid4(), uuid.uuid4()
    async with start_instance() as instance:
        _, token = await setup_test(instance, stub_engine, games=400)
        async with (
            raw_worker(instance, token, THREADS, died) as dies,
            raw_worker(instance, token, THREADS, survived) as survives,
        ):
            lost = await dies.request_batch()
            kept = await survives.request_batch()
            assert lost is not None
            assert kept is not None
            # The first worker's lease runs out while the instance is still up.
            for _ in range(2):
                instance.clock.advance(LEASE - timedelta(minutes=1))
                reply = await survives.report(kept["id"], **drawn_pairs("", 0))
                assert reply.status_code == HTTPStatus.OK, reply.text
        # The instance is down for longer than a lease.
        instance.clock.advance(4 * LEASE)

    async with (
        start_instance() as instance,
        raw_worker(instance, token, THREADS, died) as dies,
        raw_worker(instance, token, THREADS, survived) as survives,
        raw_worker(instance, token, THREADS) as newcomer,
    ):
        instance.clock.advance(LEASE - timedelta(seconds=1))
        resumed = await survives.report(kept["id"], **drawn_pairs("", 0))
        refused = await dies.report(lost["id"], **drawn_pairs("", 0))
        reissued = await newcomer.request_batch()

    assert resumed.status_code == HTTPStatus.OK, resumed.text
    assert refused.json()["type"] == "lease-expired", refused.text
    assert reissued is not None
    assert reissued["pair_start"] == lost["pair_start"]


async def test_a_lease_reissued_the_moment_it_ran_out_stays_expired_after_a_restart(
    start_instance: StartInstance, stub_engine: StubEngineRepo
) -> None:
    died = uuid.uuid4()
    async with start_instance() as instance:
        _, token = await setup_test(instance, stub_engine, games=2)
        async with (
            raw_worker(instance, token, THREADS, died) as dies,
            raw_worker(instance, token, THREADS) as later,
        ):
            lost = await dies.request_batch()
            assert lost is not None
            instance.clock.advance(LEASE)
            reissued = await later.request_batch()
            assert reissued is not None
            done = await later.report(reissued["id"], **drawn_pairs("0", 1))
            assert done.status_code == HTTPStatus.OK, done.text
        instance.clock.advance(4 * LEASE)

    async with start_instance() as instance, raw_worker(instance, token, THREADS, died) as dies:
        late = await dies.report(lost["id"], **drawn_pairs("0", 1))

    # Its pair was played and counted by the Batch that replaced it.
    assert late.json()["type"] == "lease-expired", late.text


async def test_a_report_refused_as_expired_stays_refused_after_a_restart(
    start_instance: StartInstance, stub_engine: StubEngineRepo
) -> None:
    """A late bench is refused the same way, so this case stands for it too."""
    died = uuid.uuid4()
    async with start_instance() as instance:
        test_id, token = await setup_test(instance, stub_engine, games=400)
        cookie = instance.client.cookies["plyforge_session"]
        async with raw_worker(instance, token, THREADS, died) as dies:
            lost = await dies.request_batch()
            assert lost is not None
            # The lease runs out while the instance is up, and nothing else calls.
            instance.clock.advance(LEASE)
            late = await dies.report(lost["id"], **drawn_pairs("0-1", 2))
        # The instance is down for longer than a lease.
        instance.clock.advance(2 * LEASE)

    async with start_instance() as instance, raw_worker(instance, token, THREADS, died) as dies:
        instance.client.cookies["plyforge_session"] = cookie
        again = await dies.report(lost["id"], **drawn_pairs("0-1", 2))
        counted = await results(instance, test_id)

    assert late.json()["type"] == "lease-expired", late.text
    assert again.json()["type"] == "lease-expired", again.text
    assert counted["pentanomial"] == [0, 0, 0, 0, 0]


async def test_reports_that_disagree_about_the_same_pairs_are_refused(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)
    won = {
        "finished": "0-1",
        "pentanomial": [0, 0, 0, 0, 2],
        "wins": 4,
        "losses": 0,
        "draws": 0,
        "endings": {},
    }

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        drawn = await worker.report(batch["id"], **drawn_pairs("0-1", 2))
        rewritten = await worker.report(batch["id"], **won)
        mismatched = await worker.report(batch["id"], **{**won, "wins": 0, "losses": 4})

    assert drawn.status_code == HTTPStatus.OK, drawn.text
    assert rewritten.json()["type"] == "report-invalid", rewritten.text
    assert mismatched.json()["type"] == "report-invalid", mismatched.text
    assert (await results(instance, test_id))["pentanomial"] == [0, 0, 2, 0, 0]


async def test_a_growing_report_that_counts_less_than_an_earlier_one_is_refused(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Each refused report finishes more pairs: one drops earlier endings, the other
    turns earlier drawn pairs into losses. The totals stay as they were."""
    test_id, token = await setup_test(instance, stub_engine, games=200)
    forfeits = {**drawn_pairs("0-23", 24), "endings": {"normal": 45, "time_forfeit": 3}}
    recounted = {
        "finished": "0-27",
        "pentanomial": [24, 0, 4, 0, 0],
        "wins": 0,
        "losses": 48,
        "draws": 8,
        "endings": {"normal": 53, "time_forfeit": 3},
    }

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = await worker.report(batch["id"], **forfeits)
        dropped = await worker.report(batch["id"], **drawn_pairs("0-27", 28))
        rewritten = await worker.report(batch["id"], **recounted)

    assert first.status_code == HTTPStatus.OK, first.text
    assert dropped.json()["type"] == "report-invalid", dropped.text
    assert rewritten.json()["type"] == "report-invalid", rewritten.text
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["results"] == {
        "games": 48,
        "wins": 0,
        "losses": 0,
        "draws": 48,
        "pentanomial": [0, 0, 24, 0, 0],
    }
    assert {k: v for k, v in test["endings"].items() if v} == forfeits["endings"]


async def test_a_reissued_batch_never_reaches_past_the_expired_range(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=2000)

    async with (
        raw_worker(instance, token, threads=THREADS) as dies,
        raw_worker(instance, token, threads=2 * THREADS) as bigger,
    ):
        lost = await dies.request_batch()
        assert lost is not None
        instance.clock.advance(LEASE)
        reissued = await bigger.request_batch()

    assert reissued is not None
    assert (reissued["pair_start"], reissued["pair_count"]) == (0, lost["pair_count"])


async def test_a_time_control_with_no_time_is_refused(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=7654321, message="Faster search", branch="patch")
    await instance.register_engine(stub_engine.url)

    replies = [
        await instance.client.post(
            "/api/v1/tests",
            json=draft(
                {"engine": "stub", "dev_ref": "patch", "base_ref": "main", "tc": tc, "games": 2}
            ),
        )
        for tc in ("0", "0+0", "0/10", "40/0")
    ]

    assert [r.status_code for r in replies] == [HTTPStatus.UNPROCESSABLE_CONTENT] * 4


async def test_pairs_a_dead_worker_left_go_out_again_behind_later_finished_ones(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Offers skip the finished pairs at the start of the test, but never past a gap."""
    _, token = await setup_test(instance, stub_engine, games=2000)

    async with (
        raw_worker(instance, token, threads=1) as dies,
        raw_worker(instance, token, threads=1) as goes_on,
    ):
        left = await dies.request_batch()
        assert left is not None
        start, stop = left["pair_start"], left["pair_start"] + left["pair_count"]
        assert (await dies.report(left["id"], **drawn_pairs(f"{start}-{start + 1}", 2))).is_success
        played = []
        for _ in range(3):
            batch = await goes_on.request_batch()
            assert batch is not None
            first, last = batch["pair_start"], batch["pair_start"] + batch["pair_count"] - 1
            pairs = f"{first}-{last}"
            reported = await goes_on.report(batch["id"], **drawn_pairs(pairs, last - first + 1))
            assert reported.is_success, reported.text
            played.append((first, last + 1))
            instance.clock.advance(LEASE / 2)

    # The first lease was live for the first two offers and ran out before the third.
    (second_start, second_stop), (third_start, _), reissued = played
    assert (second_start, third_start) == (stop, second_stop)
    assert reissued == (start + 2, stop)
