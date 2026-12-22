"""A real worker plays an SPSA test on several Lanes at once.

Each Lane plays its own Batches with its own one-slot fastchess, on its own CPUs. The
tests hold reports back on their way to the instance, so what overlaps is decided here,
not by how fast each fake fastchess runs. `test_lanes.py` has the instance's side, and
`worker/tests/test_lanes.py` how the worker shares its CPUs out.
"""

import json
import logging
import os
import sys
from typing import TYPE_CHECKING, NoReturn

import anyio
import httpx2
import pytest
from fake_fastchess import Staging, recorded_masks, recorded_runs
from fake_toolchain import RUST
from test_lanes import new_spsa_test
from test_openings import flag_values

from conftest import host_cc_as_gcc
from plyforge_protocol import SERVER_VERSION_HEADER

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

LANES = 2
# Pairs per Perturbation, and time controls at which a Batch is one of them or two.
PAIRS = 2
ONE_EACH = "600+6"
TWO_EACH = "35+0.35"


class Traffic(httpx2.AsyncBaseTransport):
    """A worker's calls to the instance, in order. `hold(batch)` is awaited before
    a report with whole Perturbations of `batch` goes out."""

    def __init__(
        self, instance: Instance, hold: Callable[[dict], Awaitable[None]] | None = None
    ) -> None:
        self._inner = instance.transport
        self._hold = hold
        # Each leased Batch, and each call as `hello`, `lease <Batch>`, `none` or, for
        # the first report of all its pairs, `done <Batch>`, once the instance took it.
        self.batches: dict[int, dict] = {}
        self.calls: list[str] = []
        self.server_version: str | None = None
        self._changed = anyio.Event()

    async def until(self, happened: Callable[[], bool]) -> None:
        while not happened():
            await self._changed.wait()

    async def leased(self, count: int) -> None:
        await self.until(lambda: len(self.batches) >= count)

    def done(self, batch: dict) -> bool:
        return f"done {batch['id']}" in self.calls

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        *_, before, call = request.url.path.split("/")
        batch = self.batches[int(before)] if before.isdigit() else None
        played = 0
        if call == "report":
            played = len(json.loads(request.content)["perturbations"]) * PAIRS
        if batch is not None and played and self._hold is not None:
            await self._hold(batch)
        response = await self._inner.handle_async_request(request)
        if call == "hello":
            self.calls.append("hello")
        elif call == "batch":
            leased = json.loads(await response.aread())["batch"]
            if leased is not None:
                self.batches[leased["id"]] = leased
            self.calls.append("none" if leased is None else f"lease {leased['id']}")
        elif batch is not None and played == batch["pair_count"] and not self.done(batch):
            self.calls.append(f"done {batch['id']}")
        if self.server_version is not None:
            response.headers[SERVER_VERSION_HEADER] = self.server_version
        self._changed.set()
        self._changed = anyio.Event()
        return response


async def start(
    instance: Instance, batches: int, tc: str = ONE_EACH, **settings: object
) -> tuple[int, str]:
    """An SPSA test of so many `batches` at `tc`, and a worker token."""
    pairs = batches * PAIRS * (2 if tc == TWO_EACH else 1)
    test_id = await new_spsa_test(
        instance, tc=tc, iterations=pairs, pairs_per_perturbation=PAIRS, **settings
    )
    return test_id, (await instance.new_worker_token())["token"]


async def fetch_test(instance: Instance, test_id: int) -> dict:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()


def usable_cpus(count: int) -> list[int]:
    """CPUs this machine lets the tests pin to; skips the test when it has too few."""
    if sys.platform != "linux":
        pytest.skip("needs Linux to see each process's CPUs")
    usable = sorted(os.sched_getaffinity(0))
    if len(usable) < count:
        pytest.skip(f"needs {count} CPUs")
    return usable[:count]


@pytest.mark.parametrize("threads", [1, 2])
async def test_lanes_play_at_once_each_on_its_own_cpus(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    tmp_path: Path,
    threads: int,
) -> None:
    await instance.register_stub_engine(stub_engine)
    cpus = usable_cpus(LANES * threads)
    test_id, token = await start(instance, batches=LANES, threads=threads)

    async def hold(_: dict) -> None:
        # No Lane reports its games before every Lane has a Batch.
        await traffic.leased(LANES)

    traffic = Traffic(instance, hold)

    async with start_worker(token, threads=len(cpus), cpus=cpus, transport=traffic) as worker:
        with anyio.fail_after(30):
            assert await worker.work_once() is None

    assert (await fetch_test(instance, test_id))["state"] == "finished"
    lanes = [batch["lane"]["cpu_list"] for batch in traffic.batches.values()]
    assert lanes == [cpus[:threads], cpus[threads:]]
    # fastchess and both engines keep to their Lane's CPUs, however many threads they use.
    masks = sorted(recorded_masks(tmp_path), key=lambda run: run["fastchess"])
    assert masks == [{"fastchess": lane, "engines": [lane, lane]} for lane in lanes]
    runs = recorded_runs(tmp_path)
    assert [flag_values(args, "-concurrency") for args in runs] == [["1"]] * LANES
    # fastchess pins only single-threaded games itself.
    affinities = sorted(flag_values(args, "-use-affinity") for args in runs if threads == 1)
    assert affinities == [[str(cpu)] for cpu in cpus if threads == 1]
    assert all("-use-affinity" not in args for args in runs if threads > 1)


@pytest.mark.parametrize("reprobe_due", [False, True])
async def test_a_lane_leases_again_without_waiting_for_the_others(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker, reprobe_due: bool
) -> None:
    """Even when a reprobe is due, as it finds the same Capabilities."""
    await instance.register_stub_engine(stub_engine)
    test_id, token = await start(instance, batches=4)

    async def hold(batch: dict) -> None:
        if batch is next(iter(traffic.batches.values())):
            # The first Batch lasts until the other Lane has played all the rest.
            await traffic.until(
                lambda: (
                    len(traffic.batches) == 4  # noqa: PLR2004  # all of them
                    and all(traffic.done(b) for b in list(traffic.batches.values())[1:])
                )
            )

    traffic = Traffic(instance, hold)

    async with start_worker(token, threads=LANES, transport=traffic) as worker:
        if reprobe_due:
            worker.reprobe_seconds = 0
        with anyio.fail_after(30):
            assert await worker.work_once() is None

    assert traffic.calls.count("hello") == 1
    test = await fetch_test(instance, test_id)
    assert (test["state"], test["results"]["games"]) == ("finished", 2 * PAIRS * 4)


@pytest.mark.parametrize("how", ["pause", "cancel", "shutdown"])
async def test_a_stop_reaches_every_lane(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    tmp_path: Path,
    how: str,
) -> None:
    await instance.register_stub_engine(stub_engine)
    test_id, token = await start(instance, batches=LANES + 1)
    traffic = Traffic(instance)
    # Each game lasts longer than the test allows unless fastchess is stopped.
    staging = Staging(pause_after=1, pause_seconds=60.0)

    async with start_worker(token, threads=LANES, transport=traffic, staging=staging) as worker:
        # Only how soon a Lane hears of the stop: any interval well below the limit does.
        worker.report_interval = 0.2
        with anyio.fail_after(30):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(worker.work_once)
                while True:  # nothing but its record tells that a fastchess started
                    if len(recorded_runs(tmp_path)) == LANES:
                        break
                    await anyio.sleep(0.02)
                if how == "shutdown":
                    tasks.cancel_scope.cancel()
                else:
                    stopped = await instance.client.post(f"/api/v1/tests/{test_id}/{how}")
                    assert stopped.is_success, stopped.text

    assert len(traffic.batches) == LANES
    assert len(recorded_runs(tmp_path)) == LANES
    assert not (tmp_path / "worker" / "games").exists()


async def test_lanes_share_one_build(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    await instance.register_stub_engine(stub_engine)
    # A commit no other test builds, so it isn't in the session's builds yet.
    stub_engine.commit(bench=424242, message="Built once", branch="shared")
    test_id, token = await start(instance, batches=LANES, ref="shared")

    async def hold(_: dict) -> None:
        await traffic.leased(LANES)

    traffic = Traffic(instance, hold)

    async with start_worker(token, threads=LANES, transport=traffic) as worker:
        with anyio.fail_after(60):
            assert await worker.work_once() is None

    assert (await fetch_test(instance, test_id))["state"] == "finished"
    built = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Building ")]
    assert len(built) == 1


class Relaunched(Exception):  # named for what happened, as the real one never returns
    pass


def relaunch(version: str) -> NoReturn:
    raise Relaunched(version)


@pytest.mark.parametrize("step", ["reprobe", "update"])
async def test_a_worker_wide_step_waits_until_every_lane_is_done(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    tmp_path: Path,
    step: str,
) -> None:
    """The step falls due once both Lanes play: the reprobe finds new Capabilities, or the
    instance has a new version. The first to finish leases no more while
    the other plays on, its fastchess directory left alone."""
    await instance.register_stub_engine(stub_engine)
    _, token = await start(instance, batches=2 * LANES, tc=TWO_EACH)
    tools = host_cc_as_gcc()
    games = tmp_path / "worker" / "games"
    kept: list[bool] = []
    halfway = anyio.Event()

    async def hold(batch: dict) -> None:
        await traffic.leased(LANES)
        first, second = list(traffic.batches.values())[:LANES]
        if step == "update":
            traffic.server_version = "99.0.0"
        else:
            tools.outputs.update(RUST)  # Rust is installed
            worker.reprobe_seconds = 0
        if batch is first:
            await halfway.wait()
        elif not halfway.is_set():
            # Halfway through its Batch, until the first Lane has nothing left to do.
            halfway.set()
            await traffic.until(lambda: traffic.done(first))
            await anyio.wait_all_tasks_blocked()
            kept.append((games / str(second["id"])).is_dir())

    traffic = Traffic(instance, hold)

    async with start_worker(
        token,
        threads=LANES,
        transport=traffic,
        tools=tools,
        relaunch=relaunch,
    ) as worker:
        with anyio.fail_after(30):
            assert await worker.work_once() is None
            leased = [call for call in traffic.calls if call.startswith("lease")]
            if step == "update":
                with pytest.raises(Relaunched):
                    await worker.work_once()
            else:
                assert await worker.work_once() is None

    assert len(leased) == LANES
    assert kept == [True]
    first, second = list(traffic.batches)[:LANES]
    assert traffic.calls[:3] == ["hello", f"lease {first}", f"lease {second}"]
    assert sorted(traffic.calls[3:5]) == [f"done {first}", f"done {second}"]
    # Only then the step: a hello with Rust, before the next lease, or the relaunch.
    assert traffic.calls[5:6] == (["hello"] if step == "reprobe" else [])
