"""Sharing workers fairly across tests.

A worker is offered work from the highest priority level that has a test it may play.
Within that level the threads of the workers playing each test are shared by the
tests' throughput, and a worker stays on its current test while that test is within
25% of its fair share, so it doesn't rebuild engines for a small gain. An admin may pin
a worker to some Engines, and a higher priority never interrupts a running Batch.
"""

import uuid
from http import HTTPStatus
from typing import TYPE_CHECKING

from conftest import draft, drawn_pairs, hello, raw_worker

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance, RawWorker

# Enough pairs that no test runs out while several workers lease Batches of it.
MANY_GAMES = 100_000


async def setup(instance: Instance, stub_engine: StubEngineRepo) -> str:
    """Sign in the first admin and register the stub engine with a `patch` branch;
    returns a worker token."""
    await instance.register_stub_engine(stub_engine)
    return (await instance.new_worker_token())["token"]


async def new_test(
    instance: Instance, engine: str = "stub", games: int = MANY_GAMES, **settings: object
) -> int:
    """Create a Fixed-games test of `patch` against `main` with `settings`; returns its ID."""
    response = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {
                "engine": engine,
                "dev_ref": "patch",
                "base_ref": "main",
                "tc": "10+0.1",
                "games": games,
                **settings,
            }
        ),
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()["id"]


async def next_batch_test(worker: RawWorker) -> int | None:
    batch = await worker.request_batch()
    return None if batch is None else batch["test_id"]


async def finish(worker: RawWorker, batch: dict) -> None:
    """Report every pair of the Batch finished."""
    start, count = batch["pair_start"], batch["pair_count"]
    response = await worker.report(
        batch["id"], **drawn_pairs(f"{start}-{start + count - 1}", count)
    )
    assert response.status_code == HTTPStatus.OK, response.text


async def test_the_highest_priority_wins(instance: Instance, stub_engine: StubEngineRepo) -> None:
    token = await setup(instance, stub_engine)
    await new_test(instance)
    higher = await new_test(instance, priority=1)
    await new_test(instance, priority=-1)

    async with raw_worker(instance, token, 4) as worker:
        assert await next_batch_test(worker) == higher

    test = (await instance.client.get(f"/api/v1/tests/{higher}")).json()
    assert (test["priority"], test["throughput"]) == (1, 100)


async def test_a_priority_level_with_no_free_pairs_gives_way(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await setup(instance, stub_engine)
    usual = await new_test(instance)
    higher = await new_test(instance, games=2, priority=1)

    async with raw_worker(instance, token, 4) as first, raw_worker(instance, token, 4) as second:
        assert await next_batch_test(first) == higher
        # The higher test's only pair is leased, so the next worker plays the usual one.
        assert await next_batch_test(second) == usual


async def test_threads_are_shared_by_throughput(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await setup(instance, stub_engine)
    small = await new_test(instance, throughput=100)
    large = await new_test(instance, throughput=200)

    tests = []
    for _ in range(6):
        # Each worker in turn joins while the others still play their Batches.
        async with raw_worker(instance, token, 4) as joining:
            tests.append(await next_batch_test(joining))

    # Twice the throughput, twice the workers: the large test gets four of the six.
    # Ties go to the older test.
    assert tests == [large, small, large, large, small, large]


async def stickiness(
    instance: Instance, stub_engine: StubEngineRepo, joining_threads: int
) -> tuple[int, int, int | None]:
    """A four-thread worker and a 16-thread one play the first test; then a second test
    starts, a worker of `joining_threads` joins it and the four-thread worker finishes
    its Batch. Returns both tests' IDs and the test of that worker's next Batch."""
    token = await setup(instance, stub_engine)
    first = await new_test(instance)
    async with raw_worker(instance, token, 4) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        assert batch["test_id"] == first
        async with raw_worker(instance, token, 16, hello_body=hello(16)) as big:
            assert await next_batch_test(big) == first
        second = await new_test(instance)
        async with raw_worker(
            instance, token, joining_threads, hello_body=hello(joining_threads)
        ) as joining:
            assert await next_batch_test(joining) == second
        await finish(worker, batch)
        return first, second, await next_batch_test(worker)


async def test_a_worker_stays_on_its_test_within_a_quarter_of_fair(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    # With 4 more threads, the first test would have 20 against the second's 18: its
    # ratio is 0.2 to the second's 0.18 and a fair 0.17, under 25% over fair.
    first, _, staying = await stickiness(instance, stub_engine, joining_threads=14)

    assert staying == first


async def test_a_worker_moves_once_its_test_is_over_a_quarter_past_fair(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    # Against 10 threads on the second test, the first's 0.2 is a third over fair 0.15.
    _, second, moving = await stickiness(instance, stub_engine, joining_threads=10)

    assert moving == second


async def test_a_higher_priority_waits_for_the_running_batch(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await setup(instance, stub_engine)
    usual = await new_test(instance)
    async with raw_worker(instance, token, 4) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        assert batch["test_id"] == usual
        higher = await new_test(instance, priority=1)

        start = batch["pair_start"]
        reply = await worker.report(batch["id"], **drawn_pairs(f"{start}", 1))
        assert reply.status_code == HTTPStatus.OK, reply.text
        assert reply.json()["action"] == "continue"

        await finish(worker, batch)
        assert await next_batch_test(worker) == higher


async def pin(instance: Instance, worker_id: uuid.UUID, *engines: str) -> dict:
    response = await instance.client.put(
        f"/api/v1/workers/{worker_id}/pins", json={"engines": list(engines)}
    )
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def test_an_admin_pins_a_worker_to_engines(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await setup(instance, stub_engine)
    await instance.register_engine(stub_engine.url, name="Other")
    await instance.register_engine(stub_engine.url, name="Idle")
    other = await new_test(instance, engine="other")
    stub = await new_test(instance, engine="stub")
    pinned_id, idle_id = uuid.uuid4(), uuid.uuid4()

    async with (
        raw_worker(instance, token, 4, pinned_id) as pinned,
        raw_worker(instance, token, 4, idle_id) as idle,
        raw_worker(instance, token, 4) as free,
    ):
        assert await pin(instance, pinned_id, "stub", "idle") == {"engines": ["idle", "stub"]}
        await pin(instance, idle_id, "idle")
        assert await next_batch_test(pinned) == stub
        assert await next_batch_test(idle) is None
        assert await next_batch_test(free) == other

        # Pinned to no Engine, a worker plays any test again.
        assert await pin(instance, idle_id) == {"engines": []}
        assert await next_batch_test(idle) is not None

    response = await instance.client.get(f"/api/v1/workers/{pinned_id}/pins")
    assert response.json() == {"engines": ["idle", "stub"]}


async def test_pins_name_known_workers_and_engines(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await setup(instance, stub_engine)
    worker_id = uuid.uuid4()
    async with raw_worker(instance, token, 4, worker_id):
        pass

    unknown_engine = await instance.client.put(
        f"/api/v1/workers/{worker_id}/pins", json={"engines": ["nope"]}
    )
    unknown_worker = await instance.client.put(
        f"/api/v1/workers/{uuid.uuid4()}/pins", json={"engines": ["stub"]}
    )

    assert unknown_engine.status_code == HTTPStatus.NOT_FOUND
    assert unknown_engine.json()["type"].endswith("engine-not-found")
    assert unknown_worker.status_code == HTTPStatus.NOT_FOUND
    assert unknown_worker.json()["type"].endswith("worker-not-found")


async def test_a_worker_leaves_its_test_for_a_starved_one(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await setup(instance, stub_engine)
    first = await new_test(instance)
    async with raw_worker(instance, token, 4) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        async with raw_worker(instance, token, 4) as partner:
            assert await next_batch_test(partner) == first
        third = await new_test(instance)
        async with raw_worker(instance, token, 16, hello_body=hello(16)) as big:
            assert await next_batch_test(big) == third
        starved = await new_test(instance)
        await finish(worker, batch)

        # Staying would leave the first test at exactly fair, 0.08, but the new test's
        # 0.04 is under three quarters of fair: the worker moves to it.
        assert await next_batch_test(worker) == starved


async def test_a_batch_a_worker_left_behind_no_longer_counts(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    token = await setup(instance, stub_engine)
    await instance.register_engine(stub_engine.url, name="Other")
    first = await new_test(instance, engine="stub")
    await new_test(instance, engine="other")
    mover_id = uuid.uuid4()

    async with raw_worker(instance, token, 16, mover_id, hello_body=hello(16)) as mover:
        assert await next_batch_test(mover) == first
        # Pinned elsewhere, it leaves its first Batch unfinished, and finishes a second.
        await pin(instance, mover_id, "other")
        batch = await mover.request_batch()
        assert batch is not None
        await finish(mover, batch)

    async with raw_worker(instance, token, 4) as worker:
        # No one plays either test now, so the tie goes to the older one.
        assert await next_batch_test(worker) == first
