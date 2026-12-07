"""Build failures and time losses Block a worker from one test, never the test.

A worker whose build fails reports it with the end of the build log and never
retries on its own. Crashes, time forfeits, illegal moves, disconnects and stalls
count as normal results, but a worker whose time forfeits pass 5% of its games on a
test, once it has played at least 50 there, is Blocked from it.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

from fake_fastchess import SIX_PAIRS_CRASHES, SIX_PAIRS_TIME_FORFEITS
from report_hook import ReportHook, lose, too_many_requests
from stub_engine import BUILD_ERROR, NO_BINARY

from conftest import PATCH_BENCH, drawn_pairs, raw_worker, setup_test
from plyforge_protocol import Termination

if TYPE_CHECKING:
    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance, RawWorker, StartWorker

THREADS = 2
BUILD_LOG = "cc -O1 -o stub engine.c\nengine.c:1: error: expected ';'\nmake: *** Error 1\n"


async def workers_of(instance: Instance, test_id: int) -> list[dict]:
    response = await instance.client.get(f"/api/v1/tests/{test_id}/workers")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()["workers"]


async def test_a_build_failure_blocks_the_worker_with_its_log(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)

    async with (
        raw_worker(instance, token, threads=THREADS) as broken,
        raw_worker(instance, token, threads=THREADS) as working,
    ):
        batch = await broken.request_batch(bench=False)
        assert batch is not None
        response = await broken.client.post(
            f"/worker/batch/{batch['id']}/failure",
            json={"failed": "dev", "error": "make -j exited with 2", "log": BUILD_LOG},
        )
        again = await broken.request_batch(bench=False)
        other = await working.request_batch(bench=False)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {"action": "stop", "nps_factor": None, "disabled": None}
    assert again is None
    assert other is not None
    assert other["pair_start"] == batch["pair_start"]
    [row, _] = await workers_of(instance, test_id)
    assert row["status"] == "blocked"
    assert {k: row["block"][k] for k in ("reason", "side", "detail")} == {
        "reason": "build_failed",
        "side": "dev",
        "detail": "make -j exited with 2",
    }
    log = await instance.client.get(f"/api/v1/tests/{test_id}/workers/{row['id']}/build-log")
    assert log.status_code == HTTPStatus.OK, log.text
    assert log.json() == {
        "worker": row["name"],
        "side": "dev",
        "error": "make -j exited with 2",
        "log": BUILD_LOG,
        "since": row["block"]["since"],
    }


async def test_a_worker_with_no_failed_build_has_no_build_log(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        await worker.request_batch()
        [row] = await workers_of(instance, test_id)
        log = await instance.client.get(f"/api/v1/tests/{test_id}/workers/{row['id']}/build-log")

    assert log.status_code == HTTPStatus.NOT_FOUND
    assert log.json()["type"] == "build-log-not-found"


async def test_a_real_worker_whose_build_fails_is_blocked_and_never_retries(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="Typo", branch="patch", breaks="build")
    await instance.register_engine(stub_engine.url)
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=12)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=THREADS) as worker:
        assert await worker.work_once() is None  # given a Batch, then told to stop
        retry_after = await worker.work_once()

    assert retry_after is not None  # Blocked from the only test: no second build
    after = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert after["state"] == "running"
    [row] = await workers_of(instance, test["id"])
    assert (row["block"]["reason"], row["block"]["side"]) == ("build_failed", "dev")
    assert row["block"]["detail"].startswith("make")
    log = await instance.client.get(f"/api/v1/tests/{test['id']}/workers/{row['id']}/build-log")
    assert BUILD_ERROR in log.json()["log"]


async def test_a_build_failure_reported_after_the_lease_ran_out_still_blocks(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)

    async with (
        raw_worker(instance, token, threads=THREADS) as slow,
        raw_worker(instance, token, threads=THREADS) as other,
    ):
        batch = await slow.request_batch(bench=False)
        assert batch is not None
        instance.clock.advance(timedelta(minutes=10))  # the build outlasted the lease
        reissued = await other.request_batch(bench=False)
        response = await slow.client.post(
            f"/worker/batch/{batch['id']}/failure",
            json={"failed": "dev", "error": "make -j exited with 2", "log": BUILD_LOG},
        )
        again = await slow.request_batch(bench=False)

    assert response.status_code == HTTPStatus.OK, response.text
    assert again is None  # never handed the same build again
    # The pairs had already gone to another worker, whose lease the report leaves alone.
    assert reissued is not None
    assert reissued["pair_start"] == batch["pair_start"]
    rows = {row["status"] for row in await workers_of(instance, test_id)}
    assert rows == {"blocked", "playing"}


async def test_a_build_directory_that_does_not_exist_is_a_build_failure(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="Faster search", branch="patch")
    await instance.register_engine(stub_engine.url, build_dir="nowhere")
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=12)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=THREADS) as worker:
        assert await worker.work_once() is None  # given a Batch, then Blocked
        retry_after = await worker.work_once()

    assert retry_after is not None
    [row] = await workers_of(instance, test["id"])
    assert (row["block"]["reason"], row["block"]["side"]) == ("build_failed", "dev")
    assert "nowhere" in row["block"]["detail"]


async def test_make_that_builds_no_binary_is_a_build_failure_with_its_output(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="Lost target", branch="patch", breaks="binary")
    await instance.register_engine(stub_engine.url)
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=12)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=THREADS) as worker:
        assert await worker.work_once() is None  # given a Batch, then Blocked

    [row] = await workers_of(instance, test["id"])
    assert row["block"]["reason"] == "build_failed"
    assert row["block"]["detail"].startswith("make did not produce")
    log = await instance.client.get(f"/api/v1/tests/{test['id']}/workers/{row['id']}/build-log")
    assert NO_BINARY in log.json()["log"]


async def test_a_lost_build_failure_report_is_retried_before_any_other_work(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="Typo", branch="patch", breaks="build")
    await instance.register_engine(stub_engine.url)
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=2000)
    token = (await instance.new_worker_token())["token"]

    lost, throttled = 1, 2  # which failure reports go wrong

    def lose_then_throttle(n: int, request: httpx2.Request) -> httpx2.Response | None:
        if n == lost:
            lose(request)
        return too_many_requests() if n == throttled else None

    flaky = ReportHook(instance.transport, lose_then_throttle, call="failure")
    async with start_worker(token, threads=THREADS, transport=flaky) as worker:
        assert await worker.work_once() is None  # given a Batch, then Blocked
        retry_after = await worker.work_once()

    assert flaky.reports == throttled + 1  # lost, throttled, then delivered
    assert retry_after is not None  # Blocked: no second build of the same revision
    [row] = await workers_of(instance, test["id"])
    assert row["block"]["reason"] == "build_failed"


async def report_build_failure(worker: RawWorker) -> None:
    batch = await worker.request_batch(bench=False)
    assert batch is not None
    response = await worker.client.post(
        f"/worker/batch/{batch['id']}/failure",
        json={"failed": "base", "error": "make -j exited with 2", "log": BUILD_LOG},
    )
    assert response.status_code == HTTPStatus.OK, response.text


async def build_failing(instance: Instance, test_id: int) -> bool:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()["build_failing"]


async def test_the_build_is_failing_until_some_worker_builds_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)
    before = await build_failing(instance, test_id)

    async with (
        instance.events(f"/api/v1/tests/{test_id}/events") as stream,
        raw_worker(instance, token, threads=THREADS) as broken,
        raw_worker(instance, token, threads=THREADS) as working,
    ):
        await report_build_failure(broken)
        await stream.next_event()  # the Batch
        published = (await stream.next_event())["test"]["build_failing"]
        failing = await build_failing(instance, test_id)
        await working.request_batch()  # builds both engines and benches them
        built = await build_failing(instance, test_id)

    assert (before, published, failing, built) == (False, True, True, False)


def forfeited_pairs(first: int, count: int, forfeits: int) -> dict[str, object]:
    """A report of `count` finished pairs from `first`. In `forfeits` of them Base lost
    one game on time and drew the other; the rest are two normal draws."""
    return {
        "finished": f"{first}-{first + count - 1}",
        "pentanomial": [0, 0, count - forfeits, forfeits, 0],
        "wins": forfeits,
        "losses": 0,
        "draws": 2 * count - forfeits,
        "endings": {"normal": 2 * count - forfeits, "time_forfeit": forfeits},
    }


async def test_time_forfeits_past_5_percent_block_the_worker_but_still_count(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)
    # 3 of 60 games is 5%, which doesn't pass it; 4 of 62 does.
    limit_pairs, limit_forfeits = 30, 3
    pairs, forfeits = 31, 4

    async with (
        raw_worker(instance, token, threads=4) as flaky,  # a Batch of over 31 pairs
        raw_worker(instance, token, threads=THREADS) as steady,
    ):
        batch = await flaky.request_batch()
        assert batch is not None
        assert batch["pair_count"] > pairs  # room for both reports
        first = batch["pair_start"]
        at_limit = await flaky.report(
            batch["id"], **forfeited_pairs(first, limit_pairs, limit_forfeits)
        )
        past_it = await flaky.report(batch["id"], **forfeited_pairs(first, pairs, forfeits))
        again = await flaky.request_batch(bench=False)
        other = await steady.request_batch(bench=False)

    assert at_limit.json()["action"] == "continue"
    assert past_it.status_code == HTTPStatus.OK, past_it.text
    assert past_it.json()["action"] == "stop"
    assert again is None
    # Its unfinished pairs went straight back to the test.
    assert other is not None
    assert other["pair_start"] == first + pairs
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"
    # Every game counts, each forfeit as Dev's win.
    assert (test["results"]["games"], test["results"]["wins"]) == (2 * pairs, forfeits)
    [row, _] = await workers_of(instance, test_id)
    assert row["block"]["reason"] == "time_losses"
    assert (row["block"]["time_forfeits"], row["block"]["games"]) == (forfeits, 2 * pairs)


async def test_time_forfeits_in_fewer_than_50_games_never_block(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        # A quarter of 48 games lost on time: too few games to judge the worker by.
        reply = await worker.report(batch["id"], **forfeited_pairs(batch["pair_start"], 24, 12))

    assert reply.json()["action"] == "continue"
    [row] = await workers_of(instance, test_id)
    assert row["block"] is None


async def test_time_forfeits_never_block_a_worker_on_a_depth_test(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Stands for nodes tests too: neither plays on time."""
    test_id, token = await setup_test(instance, stub_engine, games=2000, tc="D=10")

    # A fixed depth paces a pair at 240 s, so 3 pairs a slot: 12 slots give 36 pairs.
    async with raw_worker(instance, token, threads=12) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        reply = await worker.report(batch["id"], **forfeited_pairs(batch["pair_start"], 31, 4))

    assert reply.json()["action"] == "continue"
    [row] = await workers_of(instance, test_id)
    assert row["block"] is None


async def test_after_a_retry_earlier_time_forfeits_no_longer_count(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        stopped = await worker.report(batch["id"], **forfeited_pairs(batch["pair_start"], 25, 3))
        [row] = await workers_of(instance, test_id)
        await instance.client.post(f"/api/v1/tests/{test_id}/workers/{row['id']}/retry")
        retried = await worker.request_batch()
        assert retried is not None
        clean = await worker.report(retried["id"], **drawn_pairs(str(retried["pair_start"]), 1))

    assert stopped.json()["action"] == "stop"
    assert clean.json()["action"] == "continue"
    [row] = await workers_of(instance, test_id)
    assert row["block"] is None


async def test_after_a_restart_earlier_time_forfeits_no_longer_count(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        stopped = await worker.report(batch["id"], **forfeited_pairs(batch["pair_start"], 25, 3))
        await worker.restart()
        restarted = await worker.request_batch()
        assert restarted is not None
        clean = await worker.report(restarted["id"], **drawn_pairs(str(restarted["pair_start"]), 1))

    assert stopped.json()["action"] == "stop"
    assert clean.json()["action"] == "continue"
    [row] = await workers_of(instance, test_id)
    assert row["block"] is None


async def test_crashes_and_illegal_moves_count_as_results_and_show_as_endings(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=12)

    async with start_worker(token, threads=THREADS, stream=SIX_PAIRS_CRASHES) as worker:
        assert await worker.work_once() is None  # played a Batch

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    # fastchess's own summary of the recording.
    assert test["state"] == "finished"
    assert test["results"]["pentanomial"] == [0, 0, 1, 4, 1]
    assert (test["results"]["wins"], test["results"]["losses"]) == (6, 0)
    assert test["endings"] == {
        "normal": 6,
        "adjudication": 0,
        "time_forfeit": 0,
        "illegal_move": 1,
        "disconnect": 5,
        "stall": 0,
        "interrupted": 0,
    }
    [row] = await workers_of(instance, test_id)
    assert row["block"] is None


async def test_a_real_worker_losing_on_time_is_blocked_and_its_games_count(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)

    async with start_worker(token, threads=THREADS, stream=SIX_PAIRS_TIME_FORFEITS) as worker:
        assert await worker.work_once() is None  # played a Batch
        retry_after = await worker.work_once()

    assert retry_after is not None  # Blocked from the only test
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"
    games = test["results"]["games"]
    assert games > 0
    assert test["endings"]["time_forfeit"] > games * 0.05
    [row] = await workers_of(instance, test_id)
    assert row["block"]["reason"] == "time_losses"
    assert (row["block"]["time_forfeits"], row["block"]["games"]) == (
        test["endings"]["time_forfeit"],
        games,
    )


async def test_every_fastchess_ending_shows_on_the_test(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)
    one_of_each = {ending.value: 1 for ending in Termination}

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["pair_start"]
        pairs = drawn_pairs(f"{first}-{first + 3}", 4)
        response = await worker.report(batch["id"], **{**pairs, "endings": one_of_each})
        assert response.status_code == HTTPStatus.OK, response.text

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["endings"] == one_of_each


async def test_time_losses_block_the_worker_even_on_the_report_that_finishes_the_test(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    pairs, forfeits = 25, 3  # 3 of 50 games
    test_id, token = await setup_test(instance, stub_engine, games=2 * pairs)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        reply = await worker.report(batch["id"], **forfeited_pairs(0, pairs, forfeits))

    assert reply.json()["action"] == "stop"
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    [row] = await workers_of(instance, test_id)
    assert row["block"]["reason"] == "time_losses"


async def test_a_retried_worker_that_built_the_engines_keeps_the_build_from_failing(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=2000)

    async with (
        raw_worker(instance, token, threads=THREADS) as broken,
        raw_worker(instance, token, threads=THREADS) as built,
    ):
        await report_build_failure(broken)
        batch = await built.request_batch(bench=False)
        assert batch is not None
        # It built both engines, but Dev's bench crashed: Blocked, yet the build works.
        await built.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={"failed": "dev", "error": "stub-1234 bench exited with 1"},
        )
        before = await build_failing(instance, test_id)
        rows = await workers_of(instance, test_id)
        [bench_failed] = [row for row in rows if row["block"]["reason"] == "bench_failed"]
        await instance.client.post(f"/api/v1/tests/{test_id}/workers/{bench_failed['id']}/retry")
        after = await build_failing(instance, test_id)

    assert (before, after) == (False, False)
