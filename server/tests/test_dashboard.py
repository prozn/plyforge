"""The dashboard: the test list's filters, each test's pace and ETA, and the totals."""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from conftest import draft, drawn_pairs, hello, raw_worker, setup_test

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance


async def list_ids(instance: Instance, **params: str | list[str]) -> list[int]:
    response = await instance.client.get("/api/v1/tests", params=params)
    assert response.status_code == HTTPStatus.OK, response.text
    return [test["id"] for test in response.json()["items"]]


async def create_sprt(instance: Instance, elo1: float = 100, games: int | None = None) -> int:
    response = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {
                "type": "sprt",
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "tc": "10+0.1",
                "games": games,
                "sprt": {"elo0": 0, "elo1": elo1},
            }
        ),
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()["id"]


def scored_pairs(start: int, pentanomial: list[int]) -> dict[str, object]:
    """A report of finished pairs numbered from `start`, by Dev's points in each pair."""
    ll, ld, middle, wd, ww = pentanomial
    count = sum(pentanomial)
    # Each middle pair is a draw on both boards.
    wins, losses, draws = 2 * ww + wd, 2 * ll + ld, ld + wd + 2 * middle
    return {
        "finished": f"{start}-{start + count - 1}",
        "pentanomial": pentanomial,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "endings": {"normal": 2 * count},
    }


async def test_the_list_filters_tests_by_state(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    running, token = await setup_test(instance, stub_engine, games=100)
    queued = (await instance.create_test("stub", "patch", "main", games=10))["id"]
    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch()
    assert batch is not None
    assert batch["test_id"] == running

    assert await list_ids(instance, state="pending") == [queued]
    assert await list_ids(instance, state=["running", "pending"]) == [queued, running]
    assert await list_ids(instance, state="finished") == []


async def test_the_list_filters_tests_by_engine_and_author(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    stub_test, _ = await setup_test(instance, stub_engine, games=10)
    await instance.register_engine(stub_engine.url, name="Other")
    other_test = (await instance.create_test("other", "patch", "main"))["id"]

    assert await list_ids(instance, engine="other") == [other_test]
    assert await list_ids(instance, engine="stub", author="ADA") == [stub_test]
    assert await list_ids(instance, author="bob") == []


async def test_the_list_filters_finished_tests_by_verdict(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    no_verdict, token = await setup_test(instance, stub_engine, games=2)
    passed = await create_sprt(instance)
    failed = await create_sprt(instance)
    async with raw_worker(instance, token, threads=2) as worker:
        for pentanomial in ([0, 0, 1, 0, 0], [0, 0, 10, 0, 10], [10, 0, 10, 0, 0]):
            batch = await worker.request_batch()
            assert batch is not None
            report = scored_pairs(batch["pair_start"], pentanomial)
            assert (await worker.report(batch["id"], **report)).status_code == HTTPStatus.OK

    assert await list_ids(instance, verdict="passed") == [passed]
    assert await list_ids(instance, verdict="failed") == [failed]
    assert await list_ids(instance, verdict="none") == [no_verdict]


async def test_the_list_filters_tests_by_type_with_their_state_and_verdict(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    fixed, token = await setup_test(instance, stub_engine, games=2)
    passed = await create_sprt(instance)
    capped = await create_sprt(instance, games=2)
    async with raw_worker(instance, token, threads=2) as worker:
        for pentanomial in ([0, 0, 1, 0, 0], [0, 0, 10, 0, 10], [0, 0, 1, 0, 0]):
            batch = await worker.request_batch()
            assert batch is not None
            report = scored_pairs(batch["pair_start"], pentanomial)
            assert (await worker.report(batch["id"], **report)).status_code == HTTPStatus.OK
    pending = await create_sprt(instance)

    assert await list_ids(instance, type="sprt") == [pending, capped, passed]
    assert await list_ids(instance, type="sprt", state="finished") == [capped, passed]
    assert await list_ids(instance, type="sprt", verdict="none") == [capped]
    assert await list_ids(instance, type="sprt", state="finished", verdict="none") == [capped]
    assert await list_ids(instance, type="fixed_games", verdict="none") == [fixed]
    assert await list_ids(instance, type=["fixed_games", "sprt"], state="pending") == [pending]
    assert await list_ids(instance, type="spsa") == []


async def get_test(instance: Instance, test_id: int) -> dict:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()


async def test_a_fixed_games_tests_eta_follows_the_workers_playing_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    # 500 pairs at 10+0.1, which takes about 64 seconds a pair at full clock use.
    test_id, token = await setup_test(instance, stub_engine, games=1000)
    queued = await get_test(instance, test_id)
    async with (
        raw_worker(instance, token, threads=2) as first,
        raw_worker(instance, token, threads=2) as second,
    ):
        first_batch = await first.request_batch()
        assert first_batch is not None
        alone = await get_test(instance, test_id)
        assert await second.request_batch() is not None
        together = await get_test(instance, test_id)
        # The first worker finishes 10 pairs in 160 seconds, faster than nominal.
        instance.clock.advance(timedelta(seconds=160))
        await first.report(first_batch["id"], **drawn_pairs("0-9", 10))
        measured = await get_test(instance, test_id)
        # The second worker's lease runs out at 300 seconds.
        instance.clock.advance(timedelta(seconds=141))
        dropped = await get_test(instance, test_id)
        instance.clock.advance(timedelta(seconds=160))
        abandoned = await get_test(instance, test_id)

    assert (queued["workers"], queued["eta_seconds"]) == (0, None)
    assert alone["workers"] == 1
    # Two slots at the nominal pace: 500 pairs at 1/32 of a pair a second.
    assert alone["eta_seconds"] == pytest.approx(16_000)
    assert together["workers"] == len([first, second])
    assert together["eta_seconds"] == pytest.approx(8_000)
    # (10 + 2) pairs over (160 + 64) seconds, plus the second worker's nominal pace.
    assert measured["eta_seconds"] == pytest.approx(5776.84, abs=0.01)
    assert dropped["workers"] == 1
    assert dropped["eta_seconds"] == pytest.approx(9146.67, abs=0.01)
    assert (abandoned["workers"], abandoned["eta_seconds"]) == (0, None)


async def test_an_sprts_eta_waits_for_100_pairs_then_times_its_estimate(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    test_id = await create_sprt(instance, elo1=2)
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=8) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        instance.clock.advance(timedelta(seconds=100))
        await worker.report(batch["id"], **drawn_pairs("0-98", 99))
        early = await get_test(instance, test_id)
        instance.clock.advance(timedelta(seconds=100))
        await worker.report(batch["id"], **drawn_pairs("0-99", 100))
        later = await get_test(instance, test_id)

    assert early["stats"]["sprt"]["eta"]["remaining_pairs"] > 0
    assert early["eta_seconds"] is None
    remaining = later["stats"]["sprt"]["eta"]["remaining_pairs"]
    # (100 + 8) pairs over (200 + 64) seconds.
    assert later["eta_seconds"] == pytest.approx(remaining * 264 / 108)


async def history_llrs(instance: Instance, test_id: int) -> list[float]:
    history = (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json()
    return [point["llr"] for point in history["points"]]


def is_subsequence(short: list[float], long: list[float]) -> bool:
    remaining = iter(long)
    return all(any(item == candidate for candidate in remaining) for item in short)


# Reports in the trend scenario, one point each, and how many it checks along the way.
REPORTS = 120
SHORT_HISTORY = 30


async def test_an_sprts_trend_samples_the_llr_stored_with_its_history(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    fixed_id, token = await setup_test(instance, stub_engine, games=10)
    test_id = await create_sprt(instance, elo1=2)
    async with raw_worker(instance, token, threads=16) as worker:
        fixed_batch = await worker.request_batch()
        assert fixed_batch is not None
        await worker.report(fixed_batch["id"], **drawn_pairs("0-4", 5))
        batch = await worker.request_batch()
        assert batch is not None
        # Alternate pairs Dev wins and loses, so the LLR moves with every report
        # but stays between the bounds.
        pentanomial = [0, 0, 0, 0, 0]
        for count in range(1, REPORTS + 1):
            pentanomial[0 if count % 2 else 4] += 1
            await worker.report(batch["id"], **scored_pairs(0, list(pentanomial)))
            if count == SHORT_HISTORY:
                short = await get_test(instance, test_id)
                short_llrs = await history_llrs(instance, test_id)

    long = await get_test(instance, test_id)
    llrs = await history_llrs(instance, test_id)
    assert (await get_test(instance, fixed_id))["llr_trend"] is None
    assert short["llr_trend"] == short_llrs
    assert len(llrs) == REPORTS
    # Every third of 120 points, and the last.
    assert len(long["llr_trend"]) == len(range(0, REPORTS, 3)) + 1
    assert long["llr_trend"][0] == llrs[0]
    assert long["llr_trend"][-1] == llrs[-1]
    assert is_subsequence(long["llr_trend"], llrs)


async def listed(instance: Instance, test_id: int) -> dict:
    response = await instance.client.get("/api/v1/tests")
    assert response.status_code == HTTPStatus.OK, response.text
    [test] = [test for test in response.json()["items"] if test["id"] == test_id]
    return test


async def history_elos(instance: Instance, test_id: int) -> list[dict]:
    """Each history point as an Elo trend shows it: its games and Elo's 95% interval."""
    history = (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json()
    return [
        {
            "games": 2 * point["pairs"],
            "elo": point["elo"]["value"],
            "low": point["elo"]["value"] - point["elo"]["error"],
            "high": point["elo"]["value"] + point["elo"]["error"],
        }
        for point in history["points"]
    ]


# Reports in the Elo trend scenario, one point each: enough to be sampled.
ELO_REPORTS = 60


async def test_a_running_fixed_games_tests_elo_trend_samples_its_history(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=1000)
    sprt_id = await create_sprt(instance)
    async with raw_worker(instance, token, threads=16) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        assert batch["test_id"] == test_id
        before = await listed(instance, test_id)
        # Dev wins two pairs in three, so the Elo and its interval move with every report.
        pentanomial = [0, 0, 0, 0, 0]
        for count in range(1, ELO_REPORTS + 1):
            pentanomial[4 if count % 3 else 0] += 1
            reply = await worker.report(batch["id"], **scored_pairs(0, list(pentanomial)))
            assert reply.status_code == HTTPStatus.OK, reply.text

    trend = (await listed(instance, test_id))["elo_trend"]
    points = await history_elos(instance, test_id)
    finished = await instance.client.post(f"/api/v1/tests/{test_id}/finish")
    assert finished.status_code == HTTPStatus.OK, finished.text
    ended = await listed(instance, test_id)
    assert before["elo_trend"] is None
    assert (await listed(instance, sprt_id))["elo_trend"] is None
    assert len(points) == ELO_REPORTS
    # Every second of 60 points, and the last.
    assert trend == [*points[::2], points[-1]]
    assert ended["elo_trend"] is None


async def test_the_totals_count_the_workers_playing_and_their_pace(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=10)
    async with raw_worker(instance, token, threads=8):
        pass
    # That worker was last heard from longer ago than a lease lasts.
    instance.clock.advance(timedelta(minutes=6))
    async with (
        raw_worker(instance, token, threads=2) as playing,
        raw_worker(instance, token, threads=4) as idle,
    ):
        assert await playing.request_batch() is not None
        assert await idle.request_batch() is None
        response = await instance.client.get("/api/v1/instance/totals")

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {
        "workers_connected": 2,
        "workers_playing": 1,
        "threads_busy": 2,
        "threads_total": 6,
        # Two slots at 10+0.1, a pair each 64 seconds at the nominal pace.
        "games_per_minute": pytest.approx(3.75),
        "tests_running": 1,
        "webhooks_auto_disabled": 0,
    }


# A hybrid machine's Core classes, fastest first, with the worker restricted to its
# P-cores: it plays on one CPU of each of the 8, and none of the 16 E-cores.
P_CORES_ONLY = {
    "classes": [
        {"name": "P-cores", "cores": 8, "cpus": 16, "in_use": 8},
        {"name": "E-cores", "cores": 16, "cpus": 16, "in_use": 0},
    ],
    "known": True,
}
P_CORE_THREADS = 8
OTHER_THREADS = 2


async def test_the_total_threads_are_those_connected_workers_play_on(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=100)
    empty = (await instance.client.get("/api/v1/instance/totals")).json()
    async with raw_worker(instance, token, threads=4):
        pass
    instance.clock.advance(timedelta(minutes=6))
    restricted = hello(P_CORE_THREADS, cpu_list=list(range(0, 16, 2)), topology=P_CORES_ONLY)
    disabled_id = uuid.uuid4()
    async with (
        raw_worker(instance, token, threads=P_CORE_THREADS, hello_body=restricted),
        raw_worker(instance, token, threads=OTHER_THREADS),
        raw_worker(instance, token, threads=4, worker_id=disabled_id) as playing,
    ):
        assert await playing.request_batch() is not None
        disabled = await instance.client.post(
            f"/api/v1/workers/{disabled_id}/disable", json={"reason": "flaky RAM"}
        )
        assert disabled.status_code == HTTPStatus.OK, disabled.text
        totals = (await instance.client.get("/api/v1/instance/totals")).json()

    assert empty["threads_total"] == 0
    # The 8 threads the restricted worker reports, not its machine's 32 CPUs; neither the
    # offline worker's 4 nor the disabled one's, which is offered no work.
    assert totals["threads_total"] == P_CORE_THREADS + OTHER_THREADS
    # The disabled worker plays its Batch until its next report, but on no threads offered.
    assert totals["threads_busy"] == 0


async def test_a_workers_measured_pace_carries_over_to_its_next_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    # 1000 pairs; one slot gets 14 pairs a Batch at about 64 seconds a pair.
    test_id, token = await setup_test(instance, stub_engine, games=2000)
    async with raw_worker(instance, token, threads=1) as worker:
        first = await worker.request_batch()
        assert first is not None
        # All 14 in 280 seconds, much faster than nominal.
        instance.clock.advance(timedelta(seconds=280))
        reply = await worker.report(first["id"], **drawn_pairs("0-13", 14))
        assert reply.status_code == HTTPStatus.OK, reply.text
        second = await worker.request_batch()
        assert second is not None
        fresh = await get_test(instance, test_id)
        totals = (await instance.client.get("/api/v1/instance/totals")).json()
        instance.clock.advance(timedelta(seconds=100))
        await worker.report(second["id"], **drawn_pairs("14-18", 5))
        reported = await get_test(instance, test_id)

    # 986 pairs at (14 + 1) pairs over (280 + 64) seconds, not the nominal pace a
    # fresh Batch would have.
    assert fresh["eta_seconds"] == pytest.approx(22612.27, abs=0.01)
    assert totals["games_per_minute"] == pytest.approx(5.2326, abs=0.0001)
    # 981 pairs at both Batches' (19 + 1) pairs over (380 + 64) seconds.
    assert reported["eta_seconds"] == pytest.approx(21778.2, abs=0.01)


async def test_a_worker_that_moves_on_counts_only_on_its_new_test(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    first, token = await setup_test(instance, stub_engine, games=1000)
    worker_id = uuid.uuid4()
    async with raw_worker(instance, token, threads=2, worker_id=worker_id) as before:
        assert await before.request_batch() is not None
    second = (await instance.create_test("stub", "patch", "main", games=1000, priority=1))["id"]
    # It restarts while its first lease is still live, and takes the higher priority.
    async with raw_worker(instance, token, threads=2, worker_id=worker_id) as after:
        batch = await after.request_batch()
        assert batch is not None
        assert batch["test_id"] == second
        left = await get_test(instance, first)
        joined = await get_test(instance, second)
        workers = (await instance.client.get(f"/api/v1/tests/{first}/workers")).json()

    assert (left["workers"], left["eta_seconds"]) == (0, None)
    assert joined["workers"] == 1
    assert [worker["status"] for worker in workers["workers"]] == ["idle"]


async def test_a_restarted_worker_counts_once_with_its_newest_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=1000)
    worker_id = uuid.uuid4()
    async with raw_worker(instance, token, threads=2, worker_id=worker_id) as before:
        assert await before.request_batch() is not None
    # It restarts with fewer threads while its first lease is still live.
    async with raw_worker(instance, token, threads=1, worker_id=worker_id) as after:
        restarted = (await instance.client.get("/api/v1/instance/totals")).json()
        assert await after.request_batch() is not None
        test = await get_test(instance, test_id)
        totals = (await instance.client.get("/api/v1/instance/totals")).json()

    assert test["workers"] == 1
    # 500 pairs at one slot's nominal pace of a pair every 64 seconds.
    assert test["eta_seconds"] == pytest.approx(32_000)
    # Its first Batch's two slots, but no more threads than it now offers.
    assert (restarted["threads_busy"], restarted["threads_total"]) == (1, 1)
    assert (totals["threads_busy"], totals["threads_total"]) == (1, 1)
    assert totals["games_per_minute"] == pytest.approx(1.875)
