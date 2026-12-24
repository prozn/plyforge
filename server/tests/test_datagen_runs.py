"""Datagen runs, end to end through the API and the worker protocol: creating one, leasing
and uploading its Chunks, finishing at its target and downloading its Training data."""

import hashlib
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from stub_engine import DATAGEN_ARGS, DATAGEN_COMMAND, DEFAULT_BENCH
from test_networks import upload

from conftest import (
    draft,
    drawn_pairs,
    hello,
    race,
    raw_worker,
    refuse_commits,
    until_waiting,
    worker_client,
)
from plyforge import chunks, training_data
from plyforge.db import Database
from plyforge.training_data import TrainingDataLost, TrainingDataStore
from plyforge.workers import LEASE

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from stub_engine import StubEngineRepo

    from conftest import Instance, RawWorker, StartInstance

RUNS = "/api/v1/datagen-runs"
WEIGHTS = b"weights"
WEIGHTS_SHA = hashlib.sha256(WEIGHTS).hexdigest()
# Real Training data, whose README says how many positions each recording holds.
ONE_GAME = (Path(__file__).parent / "data/viriformat/mudskipper-1-game.vf").read_bytes()
THREE_GAMES = (Path(__file__).parent / "data/viriformat/mudskipper-3-games.vf").read_bytes()


async def set_up_datagen(instance: Instance, stub_engine: StubEngineRepo) -> None:
    """Sign in as an admin, with the stub engine set up for datagen."""
    await instance.create_first_admin()
    await instance.register_engine(stub_engine.url)
    response = await instance.client.patch(
        "/api/v1/engines/stub",
        json={"datagen_command": DATAGEN_COMMAND, "datagen_extra_args": DATAGEN_ARGS},
    )
    assert response.status_code == HTTPStatus.OK, response.text


@pytest.fixture
async def datagen(instance: Instance, stub_engine: StubEngineRepo) -> Instance:
    """The instance, set up by `set_up_datagen`."""
    await set_up_datagen(instance, stub_engine)
    return instance


def run_body(**settings: object) -> dict[str, object]:
    return {"engine": "stub", "ref": "main", "target_positions": 1_000_000, **settings}


async def create_run(browser: httpx2.AsyncClient, **settings: object) -> dict:
    response = await browser.post(RUNS, json=run_body(**settings))
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()


async def test_an_approver_creates_a_datagen_run_with_the_engines_settings(
    datagen: Instance, stub_engine: StubEngineRepo
) -> None:
    network = await upload(datagen.client, WEIGHTS, name="Main")
    assert network.status_code == HTTPStatus.CREATED, network.text
    await datagen.client.post(
        "/api/v1/engines/stub/profiles", json={"name": "datagen", "build_dir": "src"}
    )
    await datagen.client.patch("/api/v1/engines/stub", json={"datagen_build_profile": "datagen"})
    approver = await datagen.join("vic", role="approver")

    run = await create_run(approver, network=WEIGHTS_SHA)

    assert run == {
        "id": run["id"],
        "state": "pending",
        "engine": "stub",
        "author": "vic",
        "revision": {
            "ref": "main",
            "sha": stub_engine.sha("main"),
            "bench": DEFAULT_BENCH,
            "bench_typed": False,
        },
        "build_profile": "datagen",
        "network": {"sha256": WEIGHTS_SHA, "name": "Main"},
        "target_positions": 1_000_000,
        "games_per_chunk": 250,
        "extra_args": DATAGEN_ARGS,
        "priority": 0,
        "throughput": 100,
        "chunks": 0,
        "games": 0,
        "positions": 0,
        "data_bytes": 0,
        "data_deleted": False,
        "workers": 0,
        "eta_seconds": None,
        "blocks": [],
        "actions": ["pause", "edit", "finish", "cancel"],
        "created_at": "2026-01-01T12:00:00Z",
        "finished_at": None,
    }
    assert (await datagen.client.get(f"{RUNS}/{run['id']}")).json() == run


async def test_a_run_may_choose_its_own_settings(
    datagen: Instance, stub_engine: StubEngineRepo
) -> None:
    pinned = stub_engine.sha("main")
    run = await create_run(
        datagen.client,
        bench=42,
        network=None,
        build_profile="default",
        games_per_chunk=5,
        extra_args="--soft-nodes 100",
        priority=-5,
        throughput=50,
    )
    stub_engine.commit(bench=1, message="Moves main on")

    seen = (await datagen.client.get(f"{RUNS}/{run['id']}")).json()

    assert seen["revision"] == {"ref": "main", "sha": pinned, "bench": 42, "bench_typed": True}
    assert (seen["network"], seen["games_per_chunk"]) == (None, 5)
    assert (seen["build_profile"], seen["extra_args"]) == ("default", "--soft-nodes 100")
    assert (seen["priority"], seen["throughput"]) == (-5, 50)


async def test_the_log_shows_a_run_created_at_another_priority(datagen: Instance) -> None:
    await create_run(datagen.client, throughput=50)
    await create_run(datagen.client, priority=5)

    response = await datagen.client.get("/api/v1/audit", params={"action": "datagen_run.created"})

    assert [entry["details"] for entry in response.json()["items"]] == [
        {"target_positions": 1_000_000, "priority": 5, "throughput": 100}
    ]


async def test_an_engine_without_a_datagen_command_takes_no_runs(datagen: Instance) -> None:
    await datagen.client.patch("/api/v1/engines/stub", json={"datagen_command": None})

    response = await datagen.client.post(RUNS, json=run_body())

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    (error,) = response.json()["errors"]
    assert (error["loc"], error["type"]) == (["body", "engine"], "datagen_command_missing")


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("target_positions", 0),
        ("games_per_chunk", 10_001),
        ("priority", 1001),
        ("throughput", 0),
        ("build_profile", "nope"),
        ("network", "0" * 64),
    ],
)
async def test_bad_run_settings_are_refused_at_their_field(
    datagen: Instance, setting: str, value: object
) -> None:
    response = await datagen.client.post(RUNS, json=run_body(**{setting: value}))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [error["loc"] for error in response.json()["errors"]] == [["body", setting]]


async def test_a_network_the_build_profile_cannot_use_is_refused(datagen: Instance) -> None:
    await upload(datagen.client, WEIGHTS, name="Main")
    await datagen.client.put("/api/v1/engines/stub/default-network", json={"sha256": WEIGHTS_SHA})
    await datagen.client.patch(
        "/api/v1/engines/stub/profiles/default", json={"network_make_variable": None}
    )

    refused = await datagen.client.post(RUNS, json=run_body(network=WEIGHTS_SHA))
    # The Engine's default Network is only left out.
    run = await create_run(datagen.client)

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert refused.json()["errors"][0]["loc"] == ["body", "network"]
    assert run["network"] is None


async def test_what_a_live_run_plays_with_may_not_be_deleted(datagen: Instance) -> None:
    await upload(datagen.client, WEIGHTS, name="Main")
    await datagen.client.post(
        "/api/v1/engines/stub/profiles", json={"name": "datagen", "build_dir": "src"}
    )
    run = await create_run(datagen.client, network=WEIGHTS_SHA, build_profile="datagen")

    network = await datagen.client.delete(f"/api/v1/engines/stub/networks/{WEIGHTS_SHA}")
    profile = await datagen.client.delete("/api/v1/engines/stub/profiles/datagen")

    assert network.status_code == HTTPStatus.CONFLICT
    assert f"Datagen run {run['id']}" in network.json()["detail"]
    assert profile.status_code == HTTPStatus.CONFLICT
    assert profile.json()["type"] == "build-profile-in-use"


@asynccontextmanager
async def datagen_worker(instance: Instance, threads: int = 2) -> AsyncGenerator[RawWorker]:
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads) as worker:
        yield worker


async def lease(worker: RawWorker) -> dict:
    batch = await worker.request_batch(bench=False)
    assert batch is not None
    return batch


async def test_a_worker_leases_chunks_with_a_seed_each(
    datagen: Instance, stub_engine: StubEngineRepo
) -> None:
    await upload(datagen.client, WEIGHTS, name="Main")
    run = await create_run(datagen.client, network=WEIGHTS_SHA)

    async with datagen_worker(datagen, threads=2) as worker, datagen_worker(datagen) as other:
        batch = await lease(worker)
        beside = await lease(other)
        network = await worker.client.get(f"/worker/files/{WEIGHTS_SHA}")

    # 250 games take a thread about 5 minutes, and a Batch about 15.
    chunks = batch.pop("chunks")
    assert [chunk["index"] for chunk in chunks] == [0, 1, 2, 3, 4, 5]
    assert [chunk["index"] for chunk in beside["chunks"]] == [6, 7, 8, 9, 10, 11]
    seeds = [chunk["seed"] for chunk in chunks + beside["chunks"]]
    assert len(set(seeds)) == 12
    assert all(0 <= seed < 2**64 for seed in seeds)
    assert batch["build"].pop("compilers")
    assert batch == {
        "kind": "datagen",
        "id": batch["id"],
        "run_id": run["id"],
        "lane": {"threads": 2, "cpu_list": None},
        "build": {
            "engine": "stub",
            "repo_url": stub_engine.url,
            "ref": "main",
            "sha": stub_engine.sha("main"),
            "build_dir": "src",
            "make_targets": [],
            "make_variables": [],
            "credential": None,
            "cpu_flags": [],
            "network": {"sha256": WEIGHTS_SHA, "make_variable": "EVALFILE"},
        },
        "command": DATAGEN_COMMAND,
        "extra_args": DATAGEN_ARGS,
        "games_per_chunk": 250,
        "lease_seconds": LEASE.total_seconds(),
        "files": [WEIGHTS_SHA],
    }
    assert network.content == WEIGHTS
    assert (await datagen.client.get(f"{RUNS}/{run['id']}")).json()["state"] == "running"


def test_a_chunks_seed_follows_from_its_run_and_index() -> None:
    """The values must never change: a Chunk played again must give the same games, even
    after an upgrade. They come from `printf datagen-run:1:chunk:0 | sha256sum`."""
    assert chunks.seed(1, 0) == 10990537607630294653
    assert chunks.seed(1, 1) == 9926923469597076920


async def test_a_lost_batchs_unaccepted_chunks_go_out_again_with_the_same_seeds(
    datagen: Instance,
) -> None:
    await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as dies, datagen_worker(datagen) as later:
        lost = await lease(dies)
        await send_chunk(dies, lost, 1, THREE_GAMES)
        datagen.clock.advance(LEASE)
        again = await lease(later)

    unaccepted = [chunk for chunk in lost["chunks"] if chunk["index"] != 1]
    assert again["chunks"][: len(unaccepted)] == unaccepted
    assert again["id"] != lost["id"]


async def test_an_ineligible_worker_is_not_offered_the_run(datagen: Instance) -> None:
    await create_run(datagen.client)
    token = (await datagen.new_worker_token())["token"]

    async with raw_worker(
        datagen, token, 2, hello_body=hello(2, tools={"git": "2.53.0", "make": "4.4.1"})
    ) as worker:
        assert await worker.request_batch() is None


async def test_reports_renew_the_lease_without_pair_results(datagen: Instance) -> None:
    await create_run(datagen.client)

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        batch = await lease(worker)
        for _ in range(3):
            datagen.clock.advance(LEASE - timedelta(seconds=1))
            reply = await worker.report(batch["id"])
            assert reply.status_code == HTTPStatus.OK, reply.text
            assert reply.json()["action"] == "continue"
            assert reply.json()["lease_seconds"] == LEASE.total_seconds()
        beside = await lease(other)
        pairs = await worker.report(batch["id"], **drawn_pairs("0", 1))
        datagen.clock.advance(LEASE)
        late = await worker.report(batch["id"])

    assert not {c["index"] for c in batch["chunks"]} & {c["index"] for c in beside["chunks"]}
    assert (pairs.status_code, pairs.json()["type"]) == (422, "report-invalid")
    assert (late.status_code, late.json()["type"]) == (HTTPStatus.GONE, "lease-expired")


async def test_leases_that_ran_out_while_the_instance_was_down_are_extended(
    start_instance: StartInstance, stub_engine: StubEngineRepo
) -> None:
    async with start_instance() as before:
        await set_up_datagen(before, stub_engine)
        await create_run(before.client)
        token = (await before.new_worker_token())["token"]
        worker_id = uuid.uuid4()
        async with raw_worker(before, token, 2, worker_id) as worker:
            batch = await lease(worker)
        before.clock.advance(LEASE * 2)

    async with (
        start_instance() as after,
        worker_client(after, token, worker_id) as client,
    ):
        reply = await client.post(f"/worker/batch/{batch['id']}/report", json={})

    assert reply.status_code == HTTPStatus.OK, reply.text


async def send_chunk(worker: RawWorker, batch: dict, index: int, content: bytes) -> httpx2.Response:
    return await worker.client.put(f"/worker/batch/{batch['id']}/chunks/{index}", content=content)


async def download(instance: Instance, run: dict, **headers: str) -> httpx2.Response:
    """The run's Training data, or the part that a `range` header asks for."""
    named = {name.replace("_", "-"): value for name, value in headers.items()}
    return await instance.client.get(f"{RUNS}/{run['id']}/training-data", headers=named)


async def test_a_run_finishes_at_its_target_and_takes_the_chunks_in_flight(
    datagen: Instance,
) -> None:
    # The recordings hold 484 positions in three games and 137 in one.
    run = await create_run(datagen.client, games_per_chunk=3, target_positions=800)
    first, second, third = THREE_GAMES, ONE_GAME * 3, ONE_GAME * 3

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        batch = await lease(worker)
        slow = await lease(other)
        empty = await download(datagen, run)
        # Chunks arrive in any order, and the file keeps the order they came in.
        accepted = await send_chunk(worker, batch, 1, first)
        partway = (await datagen.client.get(f"{RUNS}/{run['id']}")).json()
        early = await download(datagen, run)
        last = await send_chunk(worker, batch, 0, second)
        finished = (await datagen.client.get(f"{RUNS}/{run['id']}")).json()
        # Even once its lease would have run out: nobody else plays the Chunk any more.
        datagen.clock.advance(LEASE)
        told = await other.report(slow["id"])
        in_flight = await send_chunk(other, slow, slow["chunks"][0]["index"], third)
        nothing_left = await worker.request_batch(bench=False)

    assert (empty.status_code, empty.json()["type"]) == (404, "no-training-data")
    assert (accepted.status_code, accepted.json()["action"]) == (HTTPStatus.OK, "continue")
    assert (partway["state"], partway["chunks"], partway["games"]) == ("running", 1, 3)
    assert (partway["positions"], partway["data_bytes"]) == (484, len(first))
    assert early.content == first
    assert last.json()["action"] == "finish"
    assert (finished["state"], finished["positions"]) == ("finished", 484 + 3 * 137)
    assert finished["finished_at"] == "2026-01-01T12:00:00Z"
    assert told.json()["action"] == "finish"
    assert (in_flight.status_code, in_flight.json()["action"]) == (HTTPStatus.OK, "finish")
    assert nothing_left is None
    after = (await datagen.client.get(f"{RUNS}/{run['id']}")).json()
    assert (after["chunks"], after["games"], after["positions"]) == (3, 9, 484 + 6 * 137)
    whole = await download(datagen, run)
    assert whole.status_code == HTTPStatus.OK
    assert whole.content == first + second + third
    assert whole.headers["content-type"] == "application/octet-stream"
    assert whole.headers["content-length"] == str(after["data_bytes"])
    assert f"plyforge-datagen-run-{run['id']}.vf" in whole.headers["content-disposition"]
    stored = [path for path in (datagen.data_dir / "training-data").rglob("*") if path.is_file()]
    assert [path.read_bytes() for path in stored] == [whole.content]


async def test_a_malformed_chunk_blocks_the_worker_until_a_retry(datagen: Instance) -> None:
    """It stands for every fault `test_viriformat.py` covers, and for a wrong number of
    games."""
    reason = "Game 3 has no terminator."
    run = await create_run(datagen.client, games_per_chunk=3)
    approver = await datagen.join("vic", role="approver")

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        batch = await lease(worker)
        async with datagen.events(f"{RUNS}/{run['id']}/events") as stream:
            rejected = await send_chunk(worker, batch, 0, THREE_GAMES[:-4])
            told = await stream.next_event()
        offered = await worker.request_batch(bench=False)
        given_back = await lease(other)
        retried = await retry(approver, run, told["run"]["blocks"][0])
        again = await worker.request_batch(bench=False)

    assert rejected.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert rejected.json()["type"] == "chunk-invalid"
    assert reason in rejected.json()["detail"]
    after = told["run"]
    assert (after["chunks"], after["data_bytes"]) == (0, 0)
    (block,) = after["blocks"]
    assert (block["reason"], block["detail"]) == ("chunk_invalid", f"Chunk 0: {reason}")
    assert offered is None
    assert given_back["chunks"] == batch["chunks"]
    assert (retried.status_code, retried.json()["blocks"]) == (HTTPStatus.OK, [])
    assert again is not None
    unblocked, blocked, _created = await history(datagen, run)
    assert (blocked["action"], blocked["actor"]) == ("datagen_run.worker_blocked", None)
    assert blocked["details"]["reason"] == "chunk_invalid"
    assert blocked["details"]["detail"] == f"Chunk 0: {reason}"
    assert (unblocked["action"], unblocked["actor"]) == ("datagen_run.worker_unblocked", "vic")
    assert unblocked["details"]["by"] == "retry"


async def history(instance: Instance, run: dict) -> list[dict]:
    """The run's History, newest first."""
    response = await instance.client.get(f"{RUNS}/{run['id']}/audit")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()["items"]


async def retry(browser: httpx2.AsyncClient, run: dict, block: dict) -> httpx2.Response:
    return await browser.post(f"{RUNS}/{run['id']}/workers/{block['worker_id']}/retry")


async def test_who_may_retry_a_worker_blocked_from_a_run(datagen: Instance) -> None:
    run = await create_run(datagen.client)
    member = await datagen.join("bob")

    async with datagen_worker(datagen) as worker:
        await send_failure(worker, await lease(worker), **CRASH)
        (block,) = await blocks_of(datagen, run)
        refused = await retry(member, run, block)
        still = await blocks_of(datagen, run)
        await datagen.client.post("/api/v1/engines/stub/owners", json={"username": "bob"})
        as_owner = await retry(member, run, block)
        nothing_left = await retry(member, run, block)

    assert (refused.status_code, refused.json()["type"]) == (403, "retry-forbidden")
    assert still == [block]
    assert (as_owner.status_code, as_owner.json()["blocks"]) == (HTTPStatus.OK, [])
    assert (nothing_left.status_code, nothing_left.json()["type"]) == (404, "block-not-found")


async def test_a_bad_chunk_blocks_nobody_once_its_lease_ran_out_or_the_run_finished(
    datagen: Instance,
) -> None:
    run = await create_run(datagen.client, games_per_chunk=3, target_positions=1)

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        lost = await lease(worker)
        datagen.clock.advance(LEASE)
        late = await send_chunk(worker, lost, 0, ONE_GAME)
        batch, beside = await lease(worker), await lease(other)
        await send_chunk(worker, batch, 0, THREE_GAMES)
        in_flight = await send_chunk(other, beside, beside["chunks"][0]["index"], ONE_GAME)

    assert (late.status_code, late.json()["type"]) == (HTTPStatus.GONE, "lease-expired")
    assert (in_flight.status_code, in_flight.json()["type"]) == (422, "chunk-invalid")
    assert "It holds 1 game, not the Chunk's 3." in in_flight.json()["detail"]
    after = (await datagen.client.get(f"{RUNS}/{run['id']}")).json()
    assert (after["state"], after["chunks"], after["blocks"]) == ("finished", 1, [])


async def test_a_worker_uploads_only_chunks_leased_to_it(datagen: Instance) -> None:
    await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        batch = await lease(worker)
        beside = await lease(other)
        unleased = await send_chunk(worker, batch, beside["chunks"][0]["index"], THREE_GAMES)
        not_theirs = await send_chunk(other, batch, 0, THREE_GAMES)
        datagen.clock.advance(LEASE)
        late = await send_chunk(worker, batch, 0, THREE_GAMES)

    assert (unleased.status_code, unleased.json()["type"]) == (404, "chunk-not-found")
    assert (not_theirs.status_code, not_theirs.json()["type"]) == (404, "batch-not-found")
    assert (late.status_code, late.json()["type"]) == (HTTPStatus.GONE, "lease-expired")


async def test_a_chunk_sent_again_is_counted_once(datagen: Instance) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        await send_chunk(worker, batch, 0, THREE_GAMES)
        again = await send_chunk(worker, batch, 0, THREE_GAMES)
        torn = await send_chunk(worker, batch, 0, THREE_GAMES[:-4])

    for reply in (again, torn):
        assert (reply.status_code, reply.json()["action"]) == (HTTPStatus.OK, "continue")
    assert (await download(datagen, run)).content == THREE_GAMES


async def test_a_batch_holds_as_many_chunks_as_the_worker_plays_in_its_length(
    datagen: Instance,
) -> None:
    """Two threads that played six Chunks in a minute play one in 20 seconds each. Counted
    with the Chunk per thread they started from, at 5 minutes each, that is 8 Chunks in
    720 thread-seconds, so 90 seconds a Chunk and 10 in 15 minutes."""
    await create_run(datagen.client, games_per_chunk=250, target_positions=10**9)
    content = THREE_GAMES * 83 + ONE_GAME

    async with datagen_worker(datagen, threads=2) as worker:
        batch = await lease(worker)
        datagen.clock.advance(timedelta(minutes=1))
        for chunk in batch["chunks"]:
            reply = await send_chunk(worker, batch, chunk["index"], content)
            assert reply.status_code == HTTPStatus.OK, reply.text
        faster = await lease(worker)

    assert [chunk["index"] for chunk in faster["chunks"]] == list(range(6, 26))


async def test_a_disabled_worker_is_told_to_stop_and_its_chunks_go_back(
    datagen: Instance,
) -> None:
    await create_run(datagen.client, games_per_chunk=3)
    token = (await datagen.new_worker_token())["token"]
    worker_id = uuid.uuid4()

    async with (
        raw_worker(datagen, token, 2, worker_id) as worker,
        datagen_worker(datagen) as other,
    ):
        batch = await lease(worker)
        await datagen.client.post(f"/api/v1/workers/{worker_id}/disable", json={"reason": "Hot"})
        # The Chunk it finished counts all the same.
        reply = await send_chunk(worker, batch, 0, THREE_GAMES)
        again = await lease(other)

    assert (reply.status_code, reply.json()["action"]) == (HTTPStatus.OK, "stop")
    assert reply.json()["disabled"] == {"by": "ada", "reason": "Hot"}
    assert again["chunks"][0]["index"] == 1


async def test_chunks_a_disabled_worker_gave_back_are_not_in_flight_at_the_finish(
    datagen: Instance,
) -> None:
    run = await create_run(datagen.client, games_per_chunk=3, target_positions=800)
    token = (await datagen.new_worker_token())["token"]
    worker_id = uuid.uuid4()

    async with (
        raw_worker(datagen, token, 2, worker_id) as worker,
        datagen_worker(datagen) as other,
    ):
        batch = await lease(worker)
        await datagen.client.post(f"/api/v1/workers/{worker_id}/disable", json={"reason": "Hot"})
        await worker.report(batch["id"])  # ends its lease
        datagen.clock.advance(timedelta(minutes=1))
        again = await lease(other)
        for chunk in again["chunks"][:2]:
            await send_chunk(other, again, chunk["index"], THREE_GAMES)
        late = await send_chunk(worker, batch, 2, THREE_GAMES)
        told = await worker.report(batch["id"])
        benched = await send_bench(worker, batch, DEFAULT_BENCH, DEFAULT_BENCH)

    after = (await datagen.client.get(f"{RUNS}/{run['id']}")).json()
    assert (after["state"], after["chunks"]) == ("finished", 2)
    for reply in (told, benched):
        assert (reply.status_code, reply.json()["type"]) == (HTTPStatus.GONE, "lease-expired")
    assert (late.status_code, late.json()["type"]) == (HTTPStatus.GONE, "lease-expired")


async def test_a_report_on_a_batch_that_is_not_the_workers_says_only_that(
    datagen: Instance,
) -> None:
    await create_run(datagen.client)

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        batch = await lease(worker)
        unknown = await other.report(batch["id"] + 1)
        not_theirs = await other.report(batch["id"], **drawn_pairs("0", 1))

    for reply in (unknown, not_theirs):
        assert (reply.status_code, reply.json()["type"]) == (404, "batch-not-found")


async def test_datagen_games_are_not_test_games(datagen: Instance) -> None:
    await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        datagen.clock.advance(timedelta(minutes=3))
        await send_chunk(worker, batch, 0, THREE_GAMES)

    (row,) = (await datagen.client.get("/api/v1/leaderboard")).json()["items"]
    assert (row["games"], row["games_7d"], row["games_30d"]) == (0, 0, 0)
    profile = (await datagen.client.get("/api/v1/users/ada")).json()
    assert sum(profile["games_per_day"]) == 0
    (machine,) = (await datagen.client.get("/api/v1/workers")).json()["items"]
    assert machine["games_7d"] == 0


async def test_only_members_download_training_data(datagen: Instance) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)
    async with datagen_worker(datagen) as worker:
        await send_chunk(worker, await lease(worker), 0, THREE_GAMES)
    member, visitor = await datagen.join("bob"), await datagen.browser()

    theirs = await member.get(f"{RUNS}/{run['id']}/training-data")
    refused = await visitor.get(f"{RUNS}/{run['id']}/training-data")

    assert theirs.content == THREE_GAMES
    assert refused.status_code == HTTPStatus.UNAUTHORIZED


async def test_a_range_of_the_training_data_ends_at_the_committed_length(
    datagen: Instance,
) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)
    path = TrainingDataStore(datagen.data_dir / "training-data").path(run["id"])
    first, second = THREE_GAMES, ONE_GAME * 3

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        await send_chunk(worker, batch, 0, first)
        with path.open("ab") as data:
            data.write(b"a Chunk not yet committed")
        resumed = await download(datagen, run, range="bytes=100-")
        nothing_new = await download(datagen, run, range=f"bytes={len(first)}-")
        await send_chunk(worker, batch, 1, second)
        added = await download(datagen, run, range=f"bytes={len(first)}-")

    assert resumed.status_code == HTTPStatus.PARTIAL_CONTENT
    assert resumed.content == first[100:]
    assert resumed.headers["content-range"] == f"bytes 100-{len(first) - 1}/{len(first)}"
    assert resumed.headers["content-length"] == str(len(first) - 100)
    assert nothing_new.status_code == HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE
    assert nothing_new.json()["type"] == "range-not-satisfiable"
    assert nothing_new.headers["content-range"] == f"bytes */{len(first)}"
    assert added.status_code == HTTPStatus.PARTIAL_CONTENT
    assert added.content == second


async def test_which_ranges_a_download_honours(datagen: Instance) -> None:
    """One range of bytes gets that part. Several, or a header that isn't one, get the whole
    file, as RFC 9110 has a server ignore those."""
    run = await create_run(datagen.client, games_per_chunk=3)
    async with datagen_worker(datagen) as worker:
        await send_chunk(worker, await lease(worker), 0, THREE_GAMES)
    whole = await download(datagen, run)
    size = len(THREE_GAMES)

    parts = {
        "bytes=0-9": THREE_GAMES[:10],
        "bytes=10-10": THREE_GAMES[10:11],
        f"bytes=10-{size * 2}": THREE_GAMES[10:],
        "bytes=-5": THREE_GAMES[-5:],
        f"bytes=-{size * 2}": THREE_GAMES,
    }
    ignored = ("bytes=0-1,5-6", "bytes=9-3", "bytes=-", "bytes=x-", "games=0-1")

    assert whole.headers["accept-ranges"] == "bytes"
    for header, content in parts.items():
        part = await download(datagen, run, range=header)
        assert (part.status_code, part.content) == (HTTPStatus.PARTIAL_CONTENT, content), header
    for header in ignored:
        answer = await download(datagen, run, range=header)
        assert (answer.status_code, answer.content) == (HTTPStatus.OK, THREE_GAMES), header
    empty = await download(datagen, run, range="bytes=-0")
    assert empty.status_code == HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE


async def test_a_download_resumes_under_its_etag_though_the_file_has_grown(
    datagen: Instance,
) -> None:
    """As a browser resumes one: `If-Range` asks for the rest only of the file it began."""
    run = await create_run(datagen.client, games_per_chunk=3)
    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        await send_chunk(worker, batch, 0, THREE_GAMES)
        begun = await download(datagen, run)
        await send_chunk(worker, batch, 1, ONE_GAME * 3)
    whole = THREE_GAMES + ONE_GAME * 3

    resumed = await download(datagen, run, range="bytes=50-", if_range=begun.headers["etag"])
    another = await download(datagen, run, range="bytes=50-", if_range='"another"')

    assert (resumed.status_code, resumed.content) == (HTTPStatus.PARTIAL_CONTENT, whole[50:])
    assert (another.status_code, another.content) == (HTTPStatus.OK, whole)


async def test_a_datagen_run_and_a_test_share_the_workers(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """At the same Priority and Throughput, a worker with nothing to choose by plays the
    test, and the next the run, which nobody plays yet."""
    await instance.register_stub_engine(stub_engine)
    await instance.client.patch("/api/v1/engines/stub", json={"datagen_command": DATAGEN_COMMAND})
    await create_run(instance.client)
    settings = {"engine": "stub", "dev_ref": "patch", "base_ref": "main", "tc": "10+0.1"}
    created = await instance.client.post(
        "/api/v1/tests", json=draft({**settings, "games": 100_000})
    )
    assert created.status_code == HTTPStatus.CREATED, created.text

    async with datagen_worker(instance) as one, datagen_worker(instance) as two:
        kinds = [(await lease(one))["kind"], (await lease(two))["kind"]]
        # Each stays on its work.
        again = [(await lease(one))["kind"], (await lease(two))["kind"]]

    assert kinds == ["test", "datagen"]
    assert again == kinds


async def test_a_chunk_over_the_size_cap_blocks_the_worker(
    datagen: Instance, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(training_data, "MAX_CHUNK_BYTES", len(THREE_GAMES) - 1)
    run = await create_run(datagen.client, games_per_chunk=3)

    async with datagen_worker(datagen) as worker:
        refused = await send_chunk(worker, await lease(worker), 0, THREE_GAMES)

    assert refused.status_code == HTTPStatus.CONTENT_TOO_LARGE
    assert refused.json()["type"] == "chunk-too-large"
    (block,) = await blocks_of(datagen, run)
    assert block["reason"] == "chunk_invalid"
    assert block["detail"].startswith("Chunk 0: The file is larger than")
    assert (await download(datagen, run)).status_code == HTTPStatus.NOT_FOUND


async def test_training_data_lost_from_the_disk_is_not_served(datagen: Instance) -> None:
    run = await create_run(datagen.client, games_per_chunk=3)
    async with datagen_worker(datagen) as worker:
        await send_chunk(worker, await lease(worker), 0, THREE_GAMES)
    path = TrainingDataStore(datagen.data_dir / "training-data").path(run["id"])
    path.write_bytes(THREE_GAMES[:-1])

    gone = await download(datagen, run)

    assert (gone.status_code, gone.json()["type"]) == (HTTPStatus.GONE, "training-data-missing")


def test_a_chunk_is_written_over_one_that_was_never_committed(tmp_path: Path) -> None:
    store, chunk = TrainingDataStore(tmp_path), tmp_path / "chunk"

    def append(committed: int, content: bytes) -> int:
        chunk.write_bytes(content)
        return store.append(1, committed, chunk)

    assert append(0, b"first") == 5
    assert append(5, b"never committed") == 20
    assert append(5, b"second") == 11
    assert store.path(1).read_bytes() == b"firstsecond"


def test_a_file_missing_committed_bytes_takes_no_more(tmp_path: Path) -> None:
    store, chunk = TrainingDataStore(tmp_path), tmp_path / "chunk"
    chunk.write_bytes(b"second")

    with pytest.raises(TrainingDataLost):
        store.append(1, 5, chunk)

    assert not store.path(1).exists()


async def test_a_chunk_lost_between_its_append_and_its_commit_leaves_no_bytes(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """As a crash there does: Postgres refuses the commit once the bytes are in the file."""
    committed, lost, replayed = ONE_GAME * 3, THREE_GAMES, ONE_GAME * 3
    assert len(lost) > len(replayed)  # so that writing over it would leave some
    worker_id = uuid.uuid4()

    async def crash(instance: Instance, token: str, batch: dict) -> None:
        await refuse_commits(own_database, "datagen_chunks", refuse=True)
        # A worker that sees the 500 the instance answers, as a real one would.
        transport = httpx2.ASGITransport(app=instance.app, raise_app_exceptions=False)
        async with worker_client(instance, token, worker_id, transport=transport) as client:
            reply = await client.put(f"/worker/batch/{batch['id']}/chunks/1", content=lost)
        assert reply.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        await refuse_commits(own_database, "datagen_chunks", refuse=False)

    async with start_instance(database=Database.connect(own_database)) as before:
        await set_up_datagen(before, stub_engine)
        run = await create_run(before.client, games_per_chunk=3)
        path = TrainingDataStore(before.data_dir / "training-data").path(run["id"])
        token = (await before.new_worker_token())["token"]
        async with raw_worker(before, token, 2, worker_id) as worker:
            batch = await lease(worker)
            await send_chunk(worker, batch, 0, committed)
        await crash(before, token, batch)
        assert path.read_bytes() == committed + lost
        assert (await download(before, run)).content == committed

    async with start_instance(database=Database.connect(own_database)) as after:
        at_startup = path.read_bytes()
        await crash(after, token, batch)
        async with worker_client(after, token, worker_id) as client:
            again = await client.put(f"/worker/batch/{batch['id']}/chunks/1", content=replayed)

    assert at_startup == committed
    assert again.status_code == HTTPStatus.OK, again.text
    assert path.read_bytes() == committed + replayed


async def test_a_restart_keeps_a_chunk_whose_commit_is_still_landing(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """The process that sent the commit is gone, but Postgres hasn't finished it when the
    next one starts."""
    async with start_instance(database=Database.connect(own_database)) as before:
        await set_up_datagen(before, stub_engine)
        run = await create_run(before.client, games_per_chunk=3)
        path = TrainingDataStore(before.data_dir / "training-data").path(run["id"])
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(THREE_GAMES)

    started = anyio.Event()

    async def restart() -> None:
        async with start_instance(database=Database.connect(own_database)):
            started.set()

    engine = create_async_engine(own_database, poolclass=NullPool)
    async with anyio.create_task_group() as tasks, engine.begin() as landing:
        await landing.execute(
            text("UPDATE datagen_runs SET data_bytes = :length"), {"length": len(THREE_GAMES)}
        )
        tasks.start_soon(restart)
        waits = await until_waiting(own_database, started.is_set, waiting=1)
    await engine.dispose()

    assert any("FROM datagen_runs" in query for query in waits)
    assert path.read_bytes() == THREE_GAMES


async def test_a_chunk_sent_twice_at_once_is_appended_once(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await set_up_datagen(instance, stub_engine)
        run = await create_run(instance.client, games_per_chunk=3)
        async with datagen_worker(instance) as worker:
            batch = await lease(worker)
            replies = await race(
                own_database,
                "SELECT 1 FROM datagen_runs FOR UPDATE",
                lambda: send_chunk(worker, batch, 0, THREE_GAMES),
                lambda: send_chunk(worker, batch, 0, THREE_GAMES),
                at="FROM datagen_runs",
            )
        after = (await instance.client.get(f"{RUNS}/{run['id']}")).json()
        whole = await download(instance, run)

    assert [reply.status_code for reply in replies] == [HTTPStatus.OK, HTTPStatus.OK]
    assert (after["chunks"], after["games"]) == (1, 3)
    assert whole.content == THREE_GAMES


async def test_a_worker_blocked_while_it_asks_for_a_batch_is_not_leased_the_run(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await set_up_datagen(instance, stub_engine)
        run = await create_run(instance.client, games_per_chunk=3)
        async with datagen_worker(instance) as worker:
            batch = await lease(worker)
            rejected, offer = await race(
                own_database,
                "SELECT 1 FROM datagen_runs FOR UPDATE",
                lambda: send_chunk(worker, batch, 0, ONE_GAME),
                worker.ask,
                at="FROM datagen_runs",
            )
        blocked = await blocks_of(instance, run)

    assert rejected.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [block["reason"] for block in blocked] == ["chunk_invalid"]
    assert offer.status_code == HTTPStatus.OK, offer.text
    assert offer.json()["batch"] is None


async def send_bench(worker: RawWorker, batch: dict, *nodes: int) -> httpx2.Response:
    return await worker.client.post(
        f"/worker/batch/{batch['id']}/bench",
        json={"bench": {"nodes": nodes, "nps": [1e6] * len(nodes)}},
    )


async def send_failure(worker: RawWorker, batch: dict, **failure: object) -> httpx2.Response:
    return await worker.client.post(f"/worker/batch/{batch['id']}/failure", json=failure)


CRASH = {"failed": "datagen", "error": "exited with 1", "log": "out of memory"}


async def blocks_of(instance: Instance, run: dict) -> list[dict]:
    return (await instance.client.get(f"{RUNS}/{run['id']}")).json()["blocks"]


async def test_a_matching_bench_renews_the_lease_however_slow_it_ran(datagen: Instance) -> None:
    run = await create_run(datagen.client)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        too_few = await send_bench(worker, batch, DEFAULT_BENCH)
        datagen.clock.advance(LEASE - timedelta(seconds=1))
        reply = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={"bench": {"nodes": [DEFAULT_BENCH] * 2, "nps": [1, 1]}},
        )
        datagen.clock.advance(LEASE - timedelta(seconds=1))
        renewed = await worker.report(batch["id"])
        datagen.clock.advance(LEASE)
        late = await send_bench(worker, batch, 1, 1)

    assert (too_few.status_code, too_few.json()["type"]) == (422, "bench-invalid")
    assert (reply.status_code, reply.json()["action"]) == (HTTPStatus.OK, "continue")
    assert renewed.json()["action"] == "continue"
    assert (late.status_code, late.json()["type"]) == (HTTPStatus.GONE, "lease-expired")
    assert await blocks_of(datagen, run) == []


async def test_a_mismatched_bench_blocks_the_worker_until_it_restarts(datagen: Instance) -> None:
    run = await create_run(datagen.client)

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        batch = await lease(worker)
        reply = await send_bench(worker, batch, DEFAULT_BENCH, 1)
        blocked = await blocks_of(datagen, run)
        offered = await worker.request_batch(bench=False)
        given_back = await lease(other)
        await worker.restart()
        after_restart = await blocks_of(datagen, run)
        again = await worker.request_batch(bench=False)

    assert (reply.status_code, reply.json()["action"]) == (HTTPStatus.OK, "stop")
    (block,) = blocked
    assert (block["reason"], block["expected"]) == ("bench_mismatch", DEFAULT_BENCH)
    assert block["reported"] == [DEFAULT_BENCH, 1]
    assert offered is None
    assert given_back["chunks"] == batch["chunks"]
    assert after_restart == []
    assert again is not None


async def test_a_run_without_a_bench_takes_the_first_consistent_one(
    datagen: Instance, stub_engine: StubEngineRepo
) -> None:
    stub_engine.commit(bench=5, message="No bench", branch="quiet", bench_line=False)
    await datagen.client.patch("/api/v1/engines/stub/profiles/default", json={"check_bench": False})
    run = await create_run(datagen.client, ref="quiet")

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        batch, beside = await lease(worker), await lease(other)
        first = await send_bench(worker, batch, 5, 5)
        different = await send_bench(other, beside, 6, 6)

    assert run["revision"]["bench"] is None
    assert (first.json()["action"], different.json()["action"]) == ("continue", "stop")
    after = (await datagen.client.get(f"{RUNS}/{run['id']}")).json()
    assert after["revision"]["bench"] == 5
    assert [block["expected"] for block in after["blocks"]] == [5]


async def test_a_failure_blocks_even_once_the_lease_ran_out_and_counts_once(
    datagen: Instance,
) -> None:
    run = await create_run(datagen.client)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        datagen.clock.advance(LEASE)
        first = await send_failure(worker, batch, **CRASH)
        # As after a lost answer.
        again = await send_failure(worker, batch, **{**CRASH, "error": "exited with 2"})
        offered = await worker.request_batch(bench=False)

    assert (first.status_code, first.json()["action"]) == (HTTPStatus.OK, "stop")
    assert again.status_code == HTTPStatus.OK, again.text
    (block,) = await blocks_of(datagen, run)
    assert (block["reason"], block["detail"]) == ("datagen_failed", "exited with 1")
    assert offered is None


async def test_a_failure_after_the_run_finished_blocks_nobody(datagen: Instance) -> None:
    run = await create_run(datagen.client, games_per_chunk=3, target_positions=1)

    async with datagen_worker(datagen) as worker, datagen_worker(datagen) as other:
        batch, beside = await lease(worker), await lease(other)
        await send_chunk(worker, batch, 0, THREE_GAMES)
        reply = await send_failure(other, beside, **CRASH)

    assert (reply.status_code, reply.json()["action"]) == (HTTPStatus.OK, "stop")
    assert await blocks_of(datagen, run) == []


async def test_messages_for_a_tests_batch_are_refused_on_a_datagen_one(datagen: Instance) -> None:
    run = await create_run(datagen.client)

    async with datagen_worker(datagen) as worker:
        batch = await lease(worker)
        bench = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench", json={"failed": "dev", "error": "crashed"}
        )
        build = await send_failure(worker, batch, failed="dev", error="make failed", log="")
        file = await send_failure(worker, batch, file="0" * 64, error="not found")

    for reply in (bench, build, file):
        assert (reply.status_code, reply.json()["type"]) == (422, "report-invalid")
    assert await blocks_of(datagen, run) == []
