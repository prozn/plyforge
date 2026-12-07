"""NPS scaling, the bench check and Blocks.

At the start of every Batch a worker benches both engines on every slot at once and
reports the result. The instance scales the test's time control by Reference NPS
over the measured speed, and Blocks a worker whose bench doesn't match from that
test only, until it restarts or someone clicks Retry.
"""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from fake_fastchess import recorded_args
from stub_engine import DEFAULT_BENCH

from conftest import PATCH_BENCH, draft, drawn_pairs, hello, raw_worker

if TYPE_CHECKING:
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, RawWorker, StartWorker

THREADS = 2
MAIN_BENCH = DEFAULT_BENCH  # the stub's first commit, on `main` (Base)
WRONG_BENCH = 111
DOUBLED = 2.0  # NPS factor of a worker at half the Reference NPS
QUADRUPLED = 4.0  # over the default limit of 3


def bench_of(nodes: int, nps: float, slots: int = THREADS) -> dict[str, list]:
    """One engine's bench on every slot, each slot giving the same result."""
    return {"nodes": [nodes] * slots, "nps": [nps] * slots}


async def report_bench(
    worker: RawWorker,
    batch_id: int,
    *,
    dev: dict[str, list] | None = None,
    base: dict[str, list] | None = None,
) -> dict:
    response = await worker.client.post(
        f"/worker/batch/{batch_id}/bench",
        json={
            "dev": dev or bench_of(PATCH_BENCH, 1_000_000),
            "base": base or bench_of(MAIN_BENCH, 1_000_000),
        },
    )
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def stub_test(
    instance: Instance, stub_engine: StubEngineRepo, reference_nps: int = 1_000_000, **test: object
) -> tuple[int, str]:
    """Register the stub engine at `reference_nps` and create a Fixed-games test of
    `patch` against `main` with any extra `test` settings; returns its ID and a token."""
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="Faster search", branch="patch")
    response = await instance.client.post(
        "/api/v1/engines",
        json={
            "name": "Stub",
            "repo_url": stub_engine.url,
            "build_dir": "src",
            "reference_nps": reference_nps,
        },
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    response = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "tc": "10+0.1",
                "games": 2000,
                **test,
            }
        ),
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    token = (await instance.new_worker_token())["token"]
    return response.json()["id"], token


async def test_the_time_control_is_scaled_by_reference_nps_over_base_speed(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await stub_test(instance, stub_engine, reference_nps=2_000_000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        reply = await report_bench(
            worker,
            batch["id"],
            dev=bench_of(PATCH_BENCH, 4_000_000),
            base=bench_of(MAIN_BENCH, 1_000_000),
        )

    # Base is the default scaling method: 2M / 1M doubles the base time and increment.
    assert reply["action"] == "play"
    assert reply["nps_factor"] == DOUBLED
    assert reply["tc"] == "20+0.2"


@pytest.mark.anyio  # before collection ends, or the parameters are lost
@pytest.mark.parametrize(
    ("method", "factor", "tc"),
    [("dev", 0.5, "5+0.05"), ("base", 2.0, "20+0.2"), ("mean", 1.25, "12.5+0.125")],
)
async def test_the_scaling_method_picks_whose_speed_counts(
    instance: Instance, stub_engine: StubEngineRepo, method: str, factor: float, tc: str
) -> None:
    _, token = await stub_test(instance, stub_engine, reference_nps=2_000_000, scale_method=method)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        reply = await report_bench(
            worker,
            batch["id"],
            dev=bench_of(PATCH_BENCH, 4_000_000),
            base=bench_of(MAIN_BENCH, 1_000_000),
        )

    assert (reply["nps_factor"], reply["tc"]) == (pytest.approx(factor), tc)


async def test_a_worker_too_slow_for_the_limit_is_refused_that_test(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await stub_test(instance, stub_engine, reference_nps=4_000_000)

    async with (
        raw_worker(instance, token, threads=THREADS) as slow,
        raw_worker(instance, token, threads=THREADS) as fast,
    ):
        batch = await slow.request_batch(bench=False)
        assert batch is not None
        reply = await report_bench(
            slow, batch["id"], base=bench_of(MAIN_BENCH, 1_000_000)
        )  # factor 4, over the default limit of 3
        again = await slow.request_batch(bench=False)
        other = await fast.request_batch(bench=False)

    assert reply["action"] == "stop"
    assert reply["nps_factor"] == QUADRUPLED
    assert again is None
    # The slow worker's pairs went straight back to the test.
    assert other is not None
    assert other["pair_start"] == batch["pair_start"]
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"


async def test_a_nodes_test_plays_unscaled_on_a_worker_too_slow_for_a_clock(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Stands for depth tests too: neither plays on time."""
    _, token = await stub_test(instance, stub_engine, reference_nps=4_000_000, tc="N=25000")

    async with raw_worker(instance, token, threads=THREADS) as slow:
        batch = await slow.request_batch(bench=False)
        assert batch is not None
        reply = await report_bench(slow, batch["id"], base=bench_of(MAIN_BENCH, 1_000_000))

    # A factor of 4 is over the default limit of 3, but nodes search the same at any speed.
    assert (reply["action"], reply["nps_factor"], reply["tc"]) == ("play", QUADRUPLED, "N=25000")


async def test_a_bench_mismatch_blocks_the_worker_but_not_the_test(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await stub_test(instance, stub_engine)

    async with (
        raw_worker(instance, token, threads=THREADS) as wrong,
        raw_worker(instance, token, threads=THREADS) as right,
    ):
        batch = await wrong.request_batch(bench=False)
        assert batch is not None
        reply = await report_bench(wrong, batch["id"], dev=bench_of(111, 1_000_000))
        again = await wrong.request_batch(bench=False)
        other = await right.request_batch(bench=False)
        assert other is not None
        played = await report_bench(right, other["id"])

    assert reply["action"] == "stop"
    assert again is None
    assert other["pair_start"] == batch["pair_start"]
    assert played["action"] == "play"
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"


async def test_a_typed_bench_wins_over_the_commits(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await stub_test(instance, stub_engine, dev_bench=111)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        reply = await report_bench(worker, batch["id"], dev=bench_of(111, 1_000_000))

    assert reply["action"] == "play"
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert (test["dev"]["bench"], test["base"]["bench"]) == (111, MAIN_BENCH)


async def test_with_the_check_on_a_side_with_no_bench_is_refused(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="No bench", branch="patch", bench_line=False)
    await instance.register_engine(stub_engine.url)
    test = {"engine": "stub", "dev_ref": "patch", "base_ref": "main", "tc": "10+0.1", "games": 2}

    refused = await instance.client.post("/api/v1/tests", json=draft(test))
    typed = await instance.client.post(
        "/api/v1/tests", json=draft({**test, "dev_bench": PATCH_BENCH})
    )

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert refused.json()["type"] == "bench-missing"
    assert "Dev" in refused.json()["detail"]
    # Located at Dev's Bench, so the form shows it beside that field.
    assert [e["loc"] for e in refused.json()["errors"]] == [["body", "dev", "bench"]]
    assert typed.status_code == HTTPStatus.CREATED


async def test_with_the_check_off_the_first_reported_bench_becomes_expected(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="No bench", branch="patch", bench_line=False)
    response = await instance.client.post(
        "/api/v1/engines",
        json={
            "name": "Stub",
            "repo_url": stub_engine.url,
            "build_dir": "src",
            "check_bench": False,
        },
    )
    assert response.json()["build_profiles"][0]["check_bench"] is False
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=2000)
    token = (await instance.new_worker_token())["token"]

    async with (
        raw_worker(instance, token, threads=THREADS) as first,
        raw_worker(instance, token, threads=THREADS) as second,
    ):
        batch = await first.request_batch(bench=False)
        assert batch is not None
        played = await report_bench(first, batch["id"], dev=bench_of(WRONG_BENCH, 1_000_000))
        other = await second.request_batch(bench=False)
        assert other is not None
        refused = await report_bench(second, other["id"], dev=bench_of(PATCH_BENCH, 1_000_000))

    assert test["dev"]["bench"] is None
    assert played["action"] == "play"
    assert refused["action"] == "stop"
    after = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert after["dev"]["bench"] == WRONG_BENCH


async def test_a_revision_lookup_gives_the_commit_and_its_bench(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    response = await instance.client.get("/api/v1/engines/stub/revision", params={"ref": "patch"})

    assert response.json() == {
        "ref": "patch",
        "sha": stub_engine.sha("patch"),
        "bench": PATCH_BENCH,
        "from_fork": False,
    }


async def workers_of(instance: Instance, test_id: int) -> list[dict]:
    response = await instance.client.get(f"/api/v1/tests/{test_id}/workers")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()["workers"]


async def test_the_workers_table_lists_blocked_workers_first_with_the_reason(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await stub_test(instance, stub_engine, reference_nps=2_000_000)

    async with (
        raw_worker(
            instance, token, threads=4, hello_body=hello(4, name="fast", cpu="Fast CPU")
        ) as fast,
        raw_worker(
            instance, token, threads=THREADS, hello_body=hello(THREADS, "wrong", "Odd CPU")
        ) as wrong,
    ):
        batch = await fast.request_batch(bench=False)
        assert batch is not None
        await report_bench(
            fast,
            batch["id"],
            dev=bench_of(PATCH_BENCH, 4_000_000, slots=4),
            base=bench_of(MAIN_BENCH, 1_000_000, slots=4),
        )
        await fast.report(batch["id"], **drawn_pairs("0-2", 3))
        reported_at = instance.clock.now()
        instance.clock.advance(timedelta(seconds=10))
        other = await wrong.request_batch(bench=False)
        assert other is not None
        await report_bench(wrong, other["id"], dev=bench_of(111, 1_000_000))
        workers = await workers_of(instance, test_id)

    assert [
        {k: w[k] for k in ("name", "owner", "cpu", "threads", "nps_factor", "pairs", "status")}
        for w in workers
    ] == [
        {
            "name": "wrong",
            "owner": "ada",
            "cpu": "Odd CPU",
            "threads": THREADS,
            "nps_factor": DOUBLED,
            "pairs": 0,
            "status": "blocked",
        },
        {
            "name": "fast",
            "owner": "ada",
            "cpu": "Fast CPU",
            "threads": 4,
            "nps_factor": DOUBLED,
            "pairs": 3,
            "status": "playing",
        },
    ]
    assert workers[0]["block"] == {
        "reason": "bench_mismatch",
        "side": "dev",
        "expected": PATCH_BENCH,
        "reported": [111, 111],
        "nps_factor": None,
        "detail": None,
        "time_forfeits": None,
        "games": None,
        "file": None,
        "since": instance.clock.now().isoformat().replace("+00:00", "Z"),
    }
    assert workers[0]["last_report_at"] is None
    assert workers[1]["block"] is None
    assert workers[1]["last_report_at"] == reported_at.isoformat().replace("+00:00", "Z")


async def test_a_too_slow_worker_shows_its_factor_in_the_table(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await stub_test(instance, stub_engine, reference_nps=4_000_000)

    async with raw_worker(instance, token, threads=THREADS) as slow:
        batch = await slow.request_batch(bench=False)
        assert batch is not None
        await report_bench(slow, batch["id"])

    [row] = await workers_of(instance, test_id)
    assert row["status"] == "blocked"
    assert row["block"]["reason"] == "too_slow"
    assert row["block"]["nps_factor"] == QUADRUPLED


async def block_one_worker(worker: RawWorker) -> None:
    batch = await worker.request_batch(bench=False)
    assert batch is not None
    reply = await report_bench(worker, batch["id"], dev=bench_of(111, 1_000_000))
    assert reply["action"] == "stop"
    assert await worker.request_batch(bench=False) is None


async def test_retry_clears_a_block(instance: Instance, stub_engine: StubEngineRepo) -> None:
    test_id, token = await stub_test(instance, stub_engine)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        await block_one_worker(worker)
        [row] = await workers_of(instance, test_id)
        retried = await instance.client.post(f"/api/v1/tests/{test_id}/workers/{row['id']}/retry")
        again = await worker.request_batch(bench=False)

    assert retried.status_code == HTTPStatus.OK, retried.text
    assert retried.json()["workers"][0]["status"] == "idle"
    assert retried.json()["workers"][0]["block"] is None
    assert again is not None


async def test_retrying_a_worker_that_is_not_blocked_is_a_404(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await stub_test(instance, stub_engine)

    response = await instance.client.post(f"/api/v1/tests/{test_id}/workers/{uuid.uuid4()}/retry")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["type"] == "block-not-found"


async def test_a_restart_clears_every_block(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await stub_test(instance, stub_engine)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        await block_one_worker(worker)
        await worker.restart()
        again = await worker.request_batch(bench=False)

    assert again is not None
    assert again["test_id"] == test_id


async def test_a_real_worker_benches_its_batch_and_plays_it_scaled(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, tmp_path: Path
) -> None:
    # The stub engine's bench reports 1M nps on every slot.
    test_id, token = await stub_test(
        instance, stub_engine, reference_nps=2_000_000, games=12, dev_hash=64, base_hash=128
    )

    async with start_worker(token, threads=THREADS) as worker:
        assert await worker.work_once() is None  # played a Batch

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    [row] = await workers_of(instance, test_id)
    assert (row["nps_factor"], row["pairs"], row["threads"]) == (DOUBLED, 6, THREADS)
    assert row["cpu"]  # whatever this machine's CPU is called
    args = recorded_args(tmp_path)
    dev = args.index("name=dev")
    base = args.index("name=base")
    assert [arg for arg in args[dev:base] if arg.startswith("option.Hash=")] == ["option.Hash=64"]
    assert [arg for arg in args[base:] if arg.startswith("option.Hash=")] == ["option.Hash=128"]


async def test_a_real_worker_with_a_wrong_bench_is_blocked_and_the_test_goes_on(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    test_id, token = await stub_test(instance, stub_engine, dev_bench=111, games=12)

    async with start_worker(token, threads=THREADS) as worker:
        assert await worker.work_once() is None  # given a Batch, then told to stop
        retry_after = await worker.work_once()

    assert retry_after is not None  # Blocked from the only test
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "running"
    assert test["results"]["games"] == 0
    [row] = await workers_of(instance, test_id)
    assert row["block"]["reported"] == [PATCH_BENCH] * THREADS


async def test_a_blocked_worker_never_sets_the_expected_bench(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="No bench", branch="patch", bench_line=False)
    await instance.client.post(
        "/api/v1/engines",
        json={
            "name": "Stub",
            "repo_url": stub_engine.url,
            "build_dir": "src",
            "check_bench": False,
        },
    )
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=2000)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        # Dev is consistent, but Base's slots disagree: a Block, so nothing is learnt.
        reply = await report_bench(
            worker, batch["id"], dev=bench_of(WRONG_BENCH, 1_000_000),
            base={"nodes": [5, 6], "nps": [1_000_000, 1_000_000]},
        )  # fmt: skip

    assert reply["action"] == "stop"
    after = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert (after["dev"]["bench"], after["base"]["bench"]) == (None, None)
    [row] = await workers_of(instance, test["id"])
    assert row["block"]["side"] == "base"


async def test_a_failed_bench_blocks_the_worker_with_the_error(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await stub_test(instance, stub_engine)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        response = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={"failed": "dev", "error": "stub-1234 bench exited with 1"},
        )
        again = await worker.request_batch(bench=False)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {"action": "stop", "nps_factor": None, "disabled": None}
    assert again is None
    [row] = await workers_of(instance, test_id)
    assert row["nps_factor"] is None
    assert {k: row["block"][k] for k in ("reason", "side", "detail")} == {
        "reason": "bench_failed",
        "side": "dev",
        "detail": "stub-1234 bench exited with 1",
    }


async def test_a_real_worker_whose_bench_crashes_is_blocked_and_the_test_goes_on(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=PATCH_BENCH, message="Broken", branch="patch", breaks="bench")
    await instance.register_engine(stub_engine.url)
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main", games=12)
    token = (await instance.new_worker_token())["token"]

    async with start_worker(token, threads=THREADS) as worker:
        assert await worker.work_once() is None  # given a Batch, then told to stop
        retry_after = await worker.work_once()

    assert retry_after is not None  # Blocked from the only test
    after = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert after["state"] == "running"
    [row] = await workers_of(instance, test["id"])
    assert (row["block"]["reason"], row["block"]["side"]) == ("bench_failed", "dev")
    assert "exited with 1" in row["block"]["detail"]


async def test_no_results_count_before_the_batch_is_benched(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await stub_test(instance, stub_engine)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        # While it builds, the worker reports nothing finished to keep its lease.
        alive = await worker.report(
            batch["id"], finished="", pentanomial=[0] * 5, wins=0, losses=0, draws=0
        )
        early = await worker.report(batch["id"], **drawn_pairs("0-2", 3))
        await report_bench(worker, batch["id"])
        later = await worker.report(batch["id"], **drawn_pairs("0-2", 3))

    assert alive.status_code == HTTPStatus.OK
    assert early.status_code == HTTPStatus.CONFLICT
    assert early.json()["type"] == "bench-required"
    assert later.status_code == HTTPStatus.OK
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["results"]["games"] == 6  # noqa: PLR2004  # the three pairs, once


async def test_a_bench_needs_one_result_per_slot(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await stub_test(instance, stub_engine)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        response = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={
                "dev": bench_of(PATCH_BENCH, 1_000_000, slots=1),
                "base": bench_of(MAIN_BENCH, 1_000_000, slots=1),
            },
        )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["type"] == "bench-invalid"


async def test_a_bench_after_the_test_finished_says_stop(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    response = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {
                "type": "sprt",
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "tc": "10+0.1",
                "sprt": {"elo0": 0, "elo1": 20},
            }
        ),
    )
    test_id = response.json()["id"]
    token = (await instance.new_worker_token())["token"]

    async with (
        raw_worker(instance, token, threads=4) as late,
        raw_worker(instance, token, threads=4) as winner,
    ):
        slow = await late.request_batch(bench=False)
        batch = await winner.request_batch()
        assert slow is not None
        assert batch is not None
        pairs = batch["pair_count"]
        first, last = batch["pair_start"], batch["pair_start"] + pairs - 1
        # Dev wins both games of all but six pairs and draws those: the LLR passes.
        won = await winner.report(
            batch["id"],
            finished=f"{first}-{last}",
            pentanomial=[0, 0, 6, 0, pairs - 6],
            wins=2 * (pairs - 6),
            losses=0,
            draws=12,
        )
        assert won.status_code == HTTPStatus.OK, won.text
        reply = await report_bench(late, slow["id"])

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["verdict"] == "passed"
    assert reply == {"action": "stop", "nps_factor": None, "disabled": None}
    assert await workers_of(instance, test_id) != []
    assert all(w["block"] is None for w in await workers_of(instance, test_id))


async def test_a_commit_bench_out_of_range_is_refused(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_first_admin()
    stub_engine.commit(bench=2**31, message="Huge bench", branch="patch")
    await instance.register_engine(stub_engine.url)

    response = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {"engine": "stub", "dev_ref": "patch", "base_ref": "main", "tc": "10+0.1", "games": 2}
        ),
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["type"] == "bench-out-of-range"
