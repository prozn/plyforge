"""The Workers table and the worker page.

Every worker that ever connected is listed, never deleted: Playing and Idle while it
was seen within the instance's inactive threshold, Offline after. Problems show only
as badges on its row. Its page shows its Blocks, Capabilities and core layout,
contribution and recent Batches, naming each test as the user page does.
"""

import uuid
from contextlib import AsyncExitStack
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from stub_engine import DEFAULT_BENCH
from test_spsa_perturbations import PARAMETERS, start_spsa_test

from conftest import PATCH_BENCH, drawn_pairs, hello, raw_worker, setup_test, worker_client
from plyforge.workers import SERVER_VERSION
from plyforge_protocol import PROTOCOL_VERSION, WORKER_ID_HEADER

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance

P_CORES = {"name": "P-cores", "cores": 8, "cpus": 16, "in_use": 8, "cpu_list": list(range(16))}
E_CORES = {"name": "E-cores", "cores": 16, "cpus": 16, "in_use": 0, "cpu_list": list(range(16, 32))}
# An i9-13900K playing on one CPU of each P-core.
HYBRID_LAYOUT = {"classes": [P_CORES, E_CORES], "known": True}


async def workers(instance: Instance, **params: str) -> list[dict]:
    response = await instance.client.get("/api/v1/workers", params=params)
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()["items"]


async def test_a_connected_worker_is_idle_until_the_inactive_threshold_then_offline(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token("home lab"))["token"]
    body = hello(
        8,
        name="forge-01",
        cpu="Intel Core i9-13900K",
        cpu_list=list(range(0, 16, 2)),
        topology=HYBRID_LAYOUT,
    )

    async with raw_worker(instance, token, 8, hello_body=body):
        [row] = await workers(instance, section="active")
        assert await workers(instance, section="offline") == []
        instance.clock.advance(timedelta(minutes=5, seconds=1))
        offline = await workers(instance, section="offline")

    assert {
        k: row[k] for k in ("name", "owner", "token_label", "state", "cpu", "os", "threads")
    } == {
        "name": "forge-01",
        "owner": "ada",
        "token_label": "home lab",
        "state": "idle",
        "cpu": "Intel Core i9-13900K",
        "os": "linux",
        "threads": 8,
    }
    assert row["core_classes"] == [P_CORES, E_CORES]
    assert row["current_test"] is None
    assert "needs_upgrade" not in row["problems"]
    assert await workers(instance, section="active") == []
    assert [w["state"] for w in offline] == ["offline"]


async def test_a_worker_playing_a_batch_shows_its_test_and_counts_in_the_totals(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with (
        raw_worker(instance, token, 4, hello_body=hello(4, name="b-player")) as player,
        raw_worker(instance, token, 2, hello_body=hello(2, name="a-idle")),
    ):
        batch = await player.request_batch()
        assert batch is not None
        await player.report(batch["id"], **drawn_pairs("0-2", 3))
        rows = await workers(instance)
        totals = (await instance.client.get("/api/v1/workers/totals")).json()

    assert [(w["name"], w["state"]) for w in rows] == [("b-player", "playing"), ("a-idle", "idle")]
    assert rows[0]["current_test"] == {
        "id": test_id,
        "type": "fixed_games",
        "state": "running",
        "verdict": None,
        "title": "",
        "engine": "stub",
        "dev_ref": "patch",
        "base_ref": "main",
        "spsa_parameters": None,
    }
    assert rows[0]["games_7d"] == 6  # noqa: PLR2004  # three finished pairs
    assert rows[0]["bench_nps"] == 1e6  # noqa: PLR2004  # RawWorker's bench
    assert totals == {
        "connected": 2,
        "playing": 1,
        "threads_busy": batch["concurrency"],
        "blocked": 0,
        "out_of_date": 0,
        "needs_upgrade": 0,
        "server_version": SERVER_VERSION,
    }


async def test_mine_keeps_the_members_own_workers(instance: Instance) -> None:
    await instance.create_first_admin()
    own = (await instance.new_worker_token())["token"]
    member = await instance.join("bob")
    response = await member.post("/api/v1/worker-tokens", json={"label": "bob's"})
    bobs = response.json()["token"]

    async with (
        raw_worker(instance, own, 2, hello_body=hello(2, name="adas")),
        raw_worker(instance, bobs, 2, hello_body=hello(2, name="bobs")),
    ):
        everyone = await workers(instance)
        mine = await workers(instance, mine="true")

    assert sorted(w["name"] for w in everyone) == ["adas", "bobs"]
    assert [(w["name"], w["owner"], w["token_label"]) for w in mine] == [
        ("adas", "ada", "home lab")
    ]


async def test_threads_busy_counts_every_thread_of_each_game(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.create_stub_test(stub_engine, 200, dev_threads=2, base_threads=1)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, 8, hello_body=hello(8)) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        totals = (await instance.client.get("/api/v1/workers/totals")).json()

    assert batch["concurrency"] == 4  # noqa: PLR2004  # 8 threads, 2 per game
    assert totals["threads_busy"] == 8  # noqa: PLR2004  # every thread


async def test_a_worker_on_a_finished_test_is_not_playing(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, 4, hello_body=hello(4)) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await instance.client.post(f"/api/v1/tests/{test_id}/finish")
        # Its lease runs on until its next report, but it has nothing left to play.
        [row] = await workers(instance)
        totals = (await instance.client.get("/api/v1/workers/totals")).json()
        page = await worker_page(instance, row["id"])

    assert (row["state"], row["current_test"], row["live_batch_count"]) == ("idle", None, 0)
    assert (page["live_batches"], [b["status"] for b in page["batches"]]) == ([], ["stopped"])
    assert (totals["playing"], totals["threads_busy"]) == (0, 0)


async def test_a_batch_stopped_by_a_pause_shows_as_stopped(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, 4, hello_body=hello(4)) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        await instance.client.post(f"/api/v1/tests/{test_id}/pause")
        reply = await worker.report(batch["id"], **drawn_pairs("0", 1))
        page = await worker_page(instance, str(worker.client.headers[WORKER_ID_HEADER]))

    assert reply.status_code == HTTPStatus.OK, reply.text
    assert reply.json()["action"] == "stop"
    assert page["state"] == "idle"
    assert [b["status"] for b in page["batches"]] == ["stopped"]


async def test_core_layout_problems_show_as_badges(instance: Instance) -> None:
    """One worker per way a layout shows a problem, and one that shows none."""
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]
    pinned = list(range(0, 16, 2))
    mixed = {
        "classes": [
            {**P_CORES, "in_use": 4},
            {**E_CORES, "in_use": 4},
        ],
        "known": True,
    }
    one_class = {"classes": [{"name": "all cores", "cores": 8, "cpus": 8, "in_use": 8}]}
    bodies = {
        "fine": hello(8, cpu_list=pinned, topology=HYBRID_LAYOUT),
        "mixed": hello(8, cpu_list=pinned, topology=mixed),
        "too-old": hello(8, cpu_list=pinned),
        "fell-back": hello(8, cpu_list=pinned, topology={**one_class, "known": False}),
        "unpinned": hello(8, os="macos", topology={**one_class, "known": True}),
    }

    async with AsyncExitStack() as stack:
        for name, body in bodies.items():
            await stack.enter_async_context(
                raw_worker(instance, token, 8, hello_body={**body, "name": name})
            )
        rows = await workers(instance)

    assert {w["name"]: w["problems"] for w in rows} == {
        "fine": [],
        "mixed": ["mixed_core_classes"],
        "too-old": ["topology_unknown"],
        "fell-back": ["topology_unknown"],
        "unpinned": ["topology_unknown"],
    }
    assert {w["name"]: w["core_classes"] for w in rows}["too-old"] == []


async def test_blocks_slow_benches_and_uneven_slots_show_as_badges(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=200)
    await instance.create_test("stub", dev_ref="patch", base_ref="main", games=200)
    layout = {
        "classes": [{"name": "all cores", "cores": 2, "cpus": 2, "in_use": 2, "cpu_list": [0, 1]}],
        "known": True,
    }
    body = hello(2, cpu_list=[0, 1], topology=layout)

    async with raw_worker(instance, token, 2, hello_body=body) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        reply = await worker.client.post(
            f"/worker/batch/{batch['id']}/bench",
            json={
                "dev": {"nodes": [PATCH_BENCH, PATCH_BENCH], "nps": [250_000, 200_000]},
                "base": {"nodes": [DEFAULT_BENCH, DEFAULT_BENCH], "nps": [250_000, 200_000]},
            },
        )
        assert reply.json()["action"] == "stop"  # too slow for the Reference NPS
        other = await worker.request_batch(bench=False)
        assert other is not None
        await worker.client.post(
            f"/worker/batch/{other['id']}/bench",
            json={
                "dev": {"nodes": [111, 111], "nps": [250_000, 200_000]},
                "base": {"nodes": [DEFAULT_BENCH, DEFAULT_BENCH], "nps": [250_000, 200_000]},
            },
        )
        [row] = await workers(instance)
        totals = (await instance.client.get("/api/v1/workers/totals")).json()
        page = await worker_page(instance, row["id"])

    assert page["slot_speeds"] == {
        "slots": [{"nps": 250_000, "slow": False}, {"nps": 200_000, "slow": True}],
        "mean": 225_000,
        "spread": 0.2,
    }
    assert row["block_count"] == 2  # noqa: PLR2004  # both tests
    assert row["problems"] == ["blocked", "uneven_speed", "too_slow"]
    assert row["bench_nps"] == 225_000  # noqa: PLR2004  # the slots' mean
    assert totals["blocked"] == 1


async def test_a_worker_on_another_version_is_out_of_date(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, 2, hello_body={**hello(2), "version": "0.0.9"}):
        [row] = await workers(instance)
        totals = (await instance.client.get("/api/v1/workers/totals")).json()

    assert (row["version"], row["out_of_date"]) == ("0.0.9", True)
    assert row["problems"][0] == "out_of_date"
    assert (totals["out_of_date"], totals["needs_upgrade"]) == (1, 0)


async def test_a_worker_refused_for_its_protocol_needs_upgrade_and_stays_connected(
    instance: Instance,
) -> None:
    """A worker left behind by an instance upgrade, its protocol no longer accepted, keeps
    calling and keeps being refused: it shows as connected, and needing an upgrade."""
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]
    worker_id = uuid.uuid4()
    body = {**hello(2), "version": "0.0.9"}
    async with raw_worker(instance, token, 2, worker_id, hello_body=body):
        pass
    instance.clock.advance(timedelta(minutes=4))

    async with worker_client(instance, token, worker_id, PROTOCOL_VERSION - 1) as old:
        refused = await old.post("/worker/batch")
    instance.clock.advance(timedelta(minutes=4))
    [row] = await workers(instance, section="active")
    totals = (await instance.client.get("/api/v1/workers/totals")).json()

    assert refused.json()["type"] == "upgrade-required"
    assert row["problems"][0] == "needs_upgrade"
    assert "out_of_date" not in row["problems"]
    assert (totals["out_of_date"], totals["needs_upgrade"]) == (0, 1)


async def test_a_refused_call_with_someone_elses_worker_id_changes_nothing(
    instance: Instance,
) -> None:
    """Only the token a worker said hello with speaks for it."""
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]
    other = (await instance.new_worker_token("other"))["token"]
    worker_id = uuid.uuid4()
    async with raw_worker(instance, token, 2, worker_id):
        pass

    async with worker_client(instance, other, worker_id, PROTOCOL_VERSION - 1) as old:
        refused = await old.post("/worker/batch")
    [row] = await workers(instance)

    assert refused.json()["type"] == "upgrade-required"
    assert "needs_upgrade" not in row["problems"]


async def worker_page(instance: Instance, worker_id: str) -> dict:
    response = await instance.client.get(f"/api/v1/workers/{worker_id}")
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def test_the_worker_page_shows_its_capabilities_and_core_layout(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]
    body = hello(
        8, ram_mb=65536, cpus=32, syzygy=6, cpu_list=list(range(0, 16, 2)), topology=HYBRID_LAYOUT
    )

    async with raw_worker(instance, token, 8, hello_body=body):
        [row] = await workers(instance)
        page = await worker_page(instance, row["id"])

    assert {
        k: page[k] for k in ("cpus", "ram_mb", "syzygy", "tools", "cpu_list", "core_classes")
    } == {
        "cpus": 32,
        "ram_mb": 65536,
        "syzygy": 6,
        "tools": {"git": "2.53.0", "make": "4.4.1", "gcc": "15.2.0"},
        "cpu_list": list(range(0, 16, 2)),
        "core_classes": [P_CORES, E_CORES],
    }
    assert "avx2" in page["cpu_flags"]
    assert page["topology_known"] is True
    assert page["slot_speeds"] is None
    assert page["created_at"] == page["last_seen_at"]
    assert page["blocks"] == []
    assert page["batches"] == []
    assert page["contribution"] == {
        "games": 0,
        "games_7d": 0,
        "games_30d": 0,
        "cpu_hours": 0.0,
        "games_per_day": [0] * 30,
    }


async def test_an_unknown_worker_is_a_404(instance: Instance) -> None:
    await instance.create_first_admin()

    response = await instance.client.get(f"/api/v1/workers/{uuid.uuid4()}")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["type"] == "worker-not-found"


async def test_contribution_counts_finished_games_by_day_and_cpu_hours(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await instance.create_stub_test(stub_engine, 2000, dev_threads=2, base_threads=2)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, 4, hello_body=hello(4)) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        instance.clock.advance(timedelta(minutes=3))
        await worker.report(batch["id"], **drawn_pairs("0-2", 3))
        today = await worker_page(instance, str(worker.client.headers[WORKER_ID_HEADER]))
        instance.clock.advance(timedelta(days=8))
        later = await worker_page(instance, str(worker.client.headers[WORKER_ID_HEADER]))

    assert today["contribution"] == {
        "games": 6,
        "games_7d": 6,
        "games_30d": 6,
        # Two threads per game, for three minutes.
        "cpu_hours": pytest.approx(batch["concurrency"] * 2 * 3 / 60),
        "games_per_day": [0] * 29 + [6],
    }
    assert later["contribution"]["games_7d"] == 0
    assert later["contribution"]["games_30d"] == 6  # noqa: PLR2004  # the same three pairs
    assert later["contribution"]["games_per_day"] == [0] * 21 + [6] + [0] * 8
    assert today["live_batches"] == [
        {
            "id": batch["id"],
            "test": {
                "id": test_id,
                "type": "fixed_games",
                "state": "running",
                "verdict": None,
                "title": "",
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "spsa_parameters": None,
            },
            "pairs": batch["pair_count"],
            "finished_pairs": 3,
            "wins": 0,
            "losses": 0,
            "draws": 6,
            "slots": batch["concurrency"],
            "threads": 4,
            "cpu_list": None,
            "created_at": today["live_batches"][0]["created_at"],
            "reported_at": today["live_batches"][0]["reported_at"],
            "lease_expires_at": today["live_batches"][0]["lease_expires_at"],
        }
    ]
    # The lease ran out with pairs unfinished, which went back to the test.
    assert later["batches"][0]["status"] == "expired"
    assert later["state"] == "offline"


async def test_the_page_lists_the_newest_10_batches_finished_ones_marked(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    # A long time control keeps each Batch to a pair or two, though the worker reports
    # at once and so looks fast.
    _, token = await setup_test(instance, stub_engine, games=2000, tc="600+6")

    async with raw_worker(instance, token, 1, hello_body=hello(1)) as worker:
        ids = []
        for _ in range(11):
            batch = await worker.request_batch()
            assert batch is not None
            last = batch["pair_start"] + batch["pair_count"] - 1
            count = batch["pair_count"]
            await worker.report(batch["id"], **drawn_pairs(f"{batch['pair_start']}-{last}", count))
            ids.append(batch["id"])
        page = await worker_page(instance, str(worker.client.headers[WORKER_ID_HEADER]))

    assert [b["id"] for b in page["batches"]] == ids[:0:-1]
    assert {b["status"] for b in page["batches"]} == {"finished"}


async def test_an_spsa_test_is_named_by_its_parameter_count(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=100)

    async with raw_worker(instance, token, 2, hello_body=hello(2)) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        page = await worker_page(instance, str(worker.client.headers[WORKER_ID_HEADER]))

    assert page["live_batches"][0]["test"]["id"] == test_id
    assert page["live_batches"][0]["test"]["spsa_parameters"] == len(PARAMETERS)


async def blocked_worker(instance: Instance, token: str, tests: int = 1) -> tuple[str, list[int]]:
    """Block a new worker of `token` by a failed build from each of `tests` new tests;
    returns its ID and the tests'."""
    test_ids = [
        (await instance.create_test("stub", dev_ref="patch", base_ref="main", games=200))["id"]
        for _ in range(tests)
    ]
    async with raw_worker(instance, token, 2) as worker:
        for _ in test_ids:
            batch = await worker.request_batch(bench=False)
            assert batch is not None
            response = await worker.client.post(
                f"/worker/batch/{batch['id']}/failure",
                json={"failed": "dev", "error": "make exited with 2", "log": "cc: error\n"},
            )
            assert response.status_code == HTTPStatus.OK, response.text
        return str(worker.client.headers[WORKER_ID_HEADER]), test_ids


async def test_the_page_lists_blocks_with_their_build_log_and_retry(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    token = (await instance.new_worker_token())["token"]
    worker_id, [test_id] = await blocked_worker(instance, token)

    page = await worker_page(instance, worker_id)

    [block] = page["blocks"]
    assert block["test"]["id"] == test_id
    assert block["block"]["reason"] == "build_failed"
    assert block["build_log"] is True
    assert block["may_retry"] is True
    assert page["may_retry_all"] is True
    assert page["problems"] == ["blocked", "topology_unknown"]
    # Its Batch ended at the Block, not by its lease running out.
    assert [b["status"] for b in page["batches"]] == ["blocked"]


async def test_retry_all_clears_every_block_and_tells_the_streams(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    token = (await instance.new_worker_token())["token"]
    worker_id, test_ids = await blocked_worker(instance, token, tests=2)
    assert len((await worker_page(instance, worker_id))["blocks"]) == 2  # noqa: PLR2004  # both tests

    async with instance.events("/api/v1/events") as stream:
        response = await instance.client.post(f"/api/v1/workers/{worker_id}/retry")
        events = [await stream.next_event() for _ in range(3)]

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()["blocks"] == []
    assert {"type": "worker.updated", "worker_id": worker_id} in events
    assert {e["test"]["id"] for e in events if e["type"] == "test.updated"} == set(test_ids)


async def test_a_worker_owner_may_retry_their_own_workers_blocks(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    bobs = (await bob.post("/api/v1/worker-tokens", json={"label": "bob's"})).json()["token"]
    worker_id, [test_id] = await blocked_worker(instance, bobs)
    carol = await instance.join("carol")

    page = (await carol.get(f"/api/v1/workers/{worker_id}")).json()
    refused = await carol.post(f"/api/v1/workers/{worker_id}/retry")
    refused_one = await carol.post(f"/api/v1/workers/{worker_id}/blocks/{test_id}/retry")
    own = (await bob.get(f"/api/v1/workers/{worker_id}")).json()
    retried = await bob.post(f"/api/v1/workers/{worker_id}/blocks/{test_id}/retry")

    assert (page["may_retry_all"], page["blocks"][0]["may_retry"]) == (False, False)
    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert refused.json()["type"] == "retry-forbidden"
    assert refused_one.status_code == HTTPStatus.FORBIDDEN
    assert (own["may_retry_all"], own["blocks"][0]["may_retry"]) == (True, True)
    assert retried.status_code == HTTPStatus.OK, retried.text
    assert retried.json()["blocks"] == []
    history = (await instance.client.get(f"/api/v1/tests/{test_id}/audit")).json()["items"]
    assert any(e["action"] == "test.worker_unblocked" for e in history)


async def test_a_hello_tells_the_instance_stream(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]
    worker_id = uuid.uuid4()

    async with (
        instance.events("/api/v1/events") as stream,
        raw_worker(instance, token, 2, worker_id),
    ):
        event = await stream.next_event()

    assert event == {"type": "worker.updated", "worker_id": str(worker_id)}
