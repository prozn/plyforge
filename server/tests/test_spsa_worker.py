"""A real worker loop plays an SPSA test's Perturbations.

The worker builds and benches once per Batch, then runs fastchess once per Perturbation,
in order, giving each side's engine its values of the tuned parameters. It reports each
Perturbation as soon as it is whole and leaves a Perturbation it didn't finish out of
every report. The fake fastchess replays `six-pairs-dev-ahead.txt`, whose first two
rounds are a pair Dev won outright and a drawn pair, whatever each run is given.

Each test is created as a member creates one, through the API.
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING

import anyio
import httpx2
import pytest
from fake_fastchess import Staging, recorded_runs
from report_hook import ReportHook, lose
from test_books import EPD, upload
from test_openings import EPD_SHA, flag_values
from test_spsa_perturbations import PARAMETERS, create_spsa_test, progress

from conftest import edit_instance_defaults
from plyforge_worker.games import GamesError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker
    from plyforge import tuning

pytestmark = pytest.mark.anyio

LEASE = timedelta(minutes=5)
# The first two rounds of the recording: WW, then DD.
TWO_ROUNDS = {"pentanomial": [0, 0, 1, 0, 1], "wins": 2, "losses": 0, "draws": 2}


class BatchSpy(httpx2.AsyncBaseTransport):
    """A worker's outgoing HTTP, keeping each Batch the instance leases it and passing
    every call on through `reports`, a `ReportHook`."""

    def __init__(self, reports: ReportHook) -> None:
        self._inner = reports
        self.batches: list[dict] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await self._inner.handle_async_request(request)
        if request.url.path == "/worker/batch":
            body = await response.aread()
            if (batch := json.loads(body)["batch"]) is not None:
                self.batches.append(batch)
        return response


def spy_on(
    instance: Instance,
    before: Callable[[int, httpx2.Request], httpx2.Response | None] | None = None,
) -> tuple[BatchSpy, ReportHook]:
    """A `BatchSpy` for a worker, and the `ReportHook` behind it, which calls `before`
    ahead of each report or else lets it through."""
    hook = ReportHook(instance.transport, before or (lambda _n, _request: None))
    return BatchSpy(hook), hook


@dataclass
class SpsaTest:
    """One SPSA test of PARAMETERS on the instance, which plays from an EPD Book."""

    instance: Instance
    stub_engine: StubEngineRepo
    connection: AsyncConnection
    id: int = 0
    token: str = field(default="", repr=False)

    async def start(self, iterations: int, pairs_per_perturbation: int | None) -> None:
        """Create the test, of `iterations`, as a member, and a worker token."""
        await self.instance.register_stub_engine(self.stub_engine)
        client = self.instance.client
        uploaded = await upload(client, EPD, name="Three moves")
        assert uploaded.is_success, uploaded.text
        saved = await edit_instance_defaults(client, "spsa", book=EPD_SHA)
        assert saved.is_success, saved.text
        # A member creates it, as through the New test form.
        member = await self.instance.join("bob")
        self.id = await create_spsa_test(member, iterations, pairs_per_perturbation)
        self.token = (await self.instance.new_worker_token())["token"]

    async def progress(self) -> tuning.Progress:
        return await progress(self.connection, self.id)

    async def from_api(self) -> dict:
        """The test as the API shows it."""
        return (await self.instance.client.get(f"/api/v1/tests/{self.id}")).json()


@pytest.fixture
def spsa_test(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> SpsaTest:
    return SpsaTest(instance, stub_engine, connection)


def engine_options(args: list[str]) -> list[list[str]]:
    """Each `-engine`'s options for the tuned parameters, Dev's first."""
    tuned = tuple(f"option.{p.name}=" for p in PARAMETERS)
    groups = []
    for i, arg in enumerate(args):
        if arg == "-engine":
            values = flag_values(args[i:], "-engine")
            groups.append([value for value in values if value.startswith(tuned)])
    return groups


def issued(perturbation: dict) -> dict[str, object]:
    """A Perturbation as a report must name it: its ID and the signs it was issued."""
    signs = {p["name"]: p["sign"] for p in perturbation["parameters"]}
    return {"id": perturbation["id"], "signs": signs}


def listed(report: dict) -> list[dict[str, object]]:
    """The Perturbations a report lists, by ID and signs."""
    return [{"id": r["id"], "signs": r["signs"]} for r in report["perturbations"]]


def idle_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The worker's log lines on how much of each fastchess run's slot time was idle."""
    return [r.getMessage() for r in caplog.records if r.getMessage().endswith("idle")]


async def test_a_worker_plays_each_perturbation_with_its_options_and_openings(
    instance: Instance, spsa_test: SpsaTest, start_worker: StartWorker, tmp_path: Path
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)
    # Opposite signs, so the two Perturbations' values differ for every parameter.
    instance.draws.queue_signs(1, 1, -1, -1)
    spy, _ = spy_on(instance)

    async with start_worker(spsa_test.token, threads=1, transport=spy) as worker:
        assert await worker.work_once() is None

    (batch,) = spy.batches
    first, second = batch["perturbations"]
    assert [(p["pair_start"], p["pair_count"]) for p in (first, second)] == [(0, 2), (2, 2)]
    assert [issued(p)["signs"] for p in (first, second)] == [
        {"Aggression": 1, "Scale": 1},
        {"Aggression": -1, "Scale": -1},
    ]
    runs = recorded_runs(tmp_path)
    assert len(runs) == 2  # noqa: PLR2004  # one fastchess run per Perturbation
    book = tmp_path / "worker" / "files" / EPD_SHA
    for args, perturbation in zip(runs, (first, second), strict=True):
        assert flag_values(args, "-rounds") == ["2"]
        assert flag_values(args, "-openings") == [
            f"file={book}",
            "format=epd",
            "order=random",
            f"start={perturbation['pair_start'] + 1}",
        ]
        assert flag_values(args, "-srand") == [str(batch["opening_seed"])]
        aggression, scale = perturbation["parameters"]
        assert isinstance(aggression["dev"], int)
        assert engine_options(args) == [
            [f"option.Aggression={aggression['dev']}", f"option.Scale={scale['dev']!r}"],
            [f"option.Aggression={aggression['base']}", f"option.Scale={scale['base']!r}"],
        ]
    first_run, second_run = (engine_options(args) for args in runs)
    for dev_or_base in range(2):
        assert set(first_run[dev_or_base]).isdisjoint(second_run[dev_or_base])
    # Both Perturbations applied, each with the recording's first two rounds.
    state = await spsa_test.progress()
    assert [sample.iteration for sample in state.samples] == [2, 4]
    test = await spsa_test.from_api()
    assert test["state"] == "finished"
    assert test["results"]["pentanomial"] == [0, 0, 2, 0, 2]


async def test_each_perturbation_logs_how_much_of_its_slot_time_was_idle(
    instance: Instance,
    spsa_test: SpsaTest,
    start_worker: StartWorker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The worker's clock ticks one second at each read: when fastchess starts, at each
    game's start and finish, and when it ends. The recording's first two rounds start
    games 1, 2, finish 2, start 3, finish 3, start 4, finish 1, finish 4: reads 1 to 8,
    and 9 at the end. Its games take 6, 1, 1 and 2 seconds."""
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)
    spy, _ = spy_on(instance)
    caplog.set_level(logging.INFO, logger="plyforge_worker.worker")

    async with start_worker(spsa_test.token, threads=2, transport=spy) as worker:
        assert await worker.work_once() is None

    (batch,) = spy.batches
    first, second = (p["id"] for p in batch["perturbations"])
    assert idle_lines(caplog) == [
        f"Batch {batch['id']}: played Perturbation {first} in 9.0s on 2 slots, "
        "10.0s of games: 44.4% idle",
        f"Batch {batch['id']}: played Perturbation {second} in 9.0s on 2 slots, "
        "10.0s of games: 44.4% idle",
    ]


async def test_automatic_perturbations_cover_twice_the_workers_concurrency(
    spsa_test: SpsaTest, start_worker: StartWorker
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=None)
    spy, _ = spy_on(spsa_test.instance)

    async with start_worker(spsa_test.token, threads=2, transport=spy) as worker:
        assert await worker.work_once() is None

    (batch,) = spy.batches
    # Two game slots, so each Perturbation covers four pairs: all four Iterations.
    assert [(p["pair_start"], p["pair_count"]) for p in batch["perturbations"]] == [(0, 4)]
    state = await spsa_test.progress()
    assert [sample.iteration for sample in state.samples] == [4]
    test = await spsa_test.from_api()
    assert test["state"] == "finished"


async def test_each_perturbation_is_reported_with_its_signs_as_soon_as_it_is_whole(
    instance: Instance, spsa_test: SpsaTest, start_worker: StartWorker
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)
    spy, hook = spy_on(instance)
    # The second Perturbation's fastchess pauses after one game, far short of the
    # 30-second report interval: only a prompt report reaches the instance meanwhile.
    staging = Staging(pause_after=1, pause_seconds=1.0, run=2)

    async with start_worker(spsa_test.token, threads=1, transport=spy, staging=staging) as worker:
        assert await worker.work_once() is None

    first, second = spy.batches[0]["perturbations"]
    assert [listed(report) for report in hook.delivered] == [
        [issued(first)],
        [issued(first), issued(second)],
    ]
    prompt = hook.delivered[0]
    assert {k: prompt[k] for k in ("finished", *TWO_ROUNDS)} == {"finished": "0-1", **TWO_ROUNDS}
    assert prompt["perturbations"] == [{**issued(first), **TWO_ROUNDS}]


async def test_a_stop_mid_perturbation_leaves_it_out_and_starts_no_more(
    spsa_test: SpsaTest,
    start_worker: StartWorker,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    instance = spsa_test.instance
    await spsa_test.start(iterations=3, pairs_per_perturbation=1)
    caplog.set_level(logging.INFO, logger="plyforge_worker.worker")
    # Long enough to cancel the test between two reports. A cancelled test keeps the
    # lease, so the worker's last report reaches the instance too.
    report_interval = 1.0
    spy, hook = spy_on(instance)
    # The second Perturbation's one pair stalls after its first game.
    staging = Staging(pause_after=1, pause_seconds=60.0, run=2)

    async with start_worker(spsa_test.token, threads=1, transport=spy, staging=staging) as worker:
        worker.report_interval = report_interval
        with anyio.fail_after(30):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(worker.work_once)
                await hook.delivery_after(0)  # the first Perturbation, whole
                cancelled = await instance.client.post(f"/api/v1/tests/{spsa_test.id}/cancel")
                assert cancelled.is_success, cancelled.text

    first, second, *_ = spy.batches[0]["perturbations"]
    # The stopped run still logs its time. How far it got before the stop is up to the
    # report interval, so the line is checked only for whose it is.
    assert [line.split(" in ")[0] for line in idle_lines(caplog)] == [
        f"Batch {spy.batches[0]['id']}: played Perturbation {first['id']}",
        f"Batch {spy.batches[0]['id']}: played Perturbation {second['id']}",
    ]
    assert len(recorded_runs(tmp_path)) == 2  # noqa: PLR2004  # the third never started
    assert len(hook.delivered) >= 2  # noqa: PLR2004  # the prompt one and the last
    for report in hook.delivered:
        assert report["finished"] == "0"
        assert listed(report) == [issued(first)]
        # The first pair is the recording's WW; the second Perturbation's lone game is
        # in no field.
        assert (report["pentanomial"], report["wins"], report["draws"]) == ([0, 0, 0, 0, 1], 2, 0)
        assert sum(report["endings"].values()) == 2  # noqa: PLR2004  # the first pair's games
    state = await spsa_test.progress()
    assert state.iterations == 1
    test = await spsa_test.from_api()
    assert test["state"] == "cancelled"
    assert test["results"]["pentanomial"] == [0, 0, 0, 0, 1]


async def test_fastchess_failing_mid_perturbation_still_reports_the_whole_ones(
    instance: Instance,
    spsa_test: SpsaTest,
    start_worker: StartWorker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)
    spy, hook = spy_on(instance)
    caplog.set_level(logging.INFO, logger="plyforge_worker.worker")
    # The second Perturbation's fastchess fails after one game.
    staging = Staging(exit_after=1, run=2)

    async with start_worker(spsa_test.token, threads=1, transport=spy, staging=staging) as worker:
        with pytest.raises(GamesError):
            await worker.work_once()

    first, _ = spy.batches[0]["perturbations"]
    # The failed run logs no time: only the first Perturbation's run does.
    assert [line.split(" in ")[0] for line in idle_lines(caplog)] == [
        f"Batch {spy.batches[0]['id']}: played Perturbation {first['id']}"
    ]
    assert hook.delivered
    assert {report["finished"] for report in hook.delivered} == {"0-1"}
    assert listed(hook.delivered[-1]) == [issued(first)]
    state = await spsa_test.progress()
    assert state.iterations == 2  # noqa: PLR2004  # the first Perturbation's pairs
    test = await spsa_test.from_api()
    assert test["state"] == "running"
    assert test["results"]["pentanomial"] == TWO_ROUNDS["pentanomial"]


async def test_lost_reports_are_retried_and_each_perturbation_applies_once(
    instance: Instance, spsa_test: SpsaTest, start_worker: StartWorker
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)
    lost = 2

    def lose_the_first(n: int, request: httpx2.Request) -> None:
        if n <= lost:
            lose(request)

    spy, flaky = spy_on(instance, lose_the_first)
    # The second Perturbation stalls, so the first one's report is retried meanwhile.
    staging = Staging(pause_after=1, pause_seconds=1.0, run=2)

    async with start_worker(spsa_test.token, threads=1, transport=spy, staging=staging) as worker:
        assert await worker.work_once() is None

    assert flaky.reports > lost
    assert len(flaky.delivered[0]["perturbations"]) == 1  # the first, retried till it got in
    state = await spsa_test.progress()
    assert [sample.iteration for sample in state.samples] == [2, 4]  # each applied once
    test = await spsa_test.from_api()
    assert test["state"] == "finished"
    assert test["results"]["pentanomial"] == [0, 0, 2, 0, 2]


async def test_a_late_report_drops_the_batch_and_its_pairs_return_with_new_perturbations(
    instance: Instance, spsa_test: SpsaTest, start_worker: StartWorker, tmp_path: Path
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)

    def stall_the_first(n: int, _: httpx2.Request) -> None:
        if n == 1:  # the first Perturbation's report arrives after the lease ran out
            instance.clock.advance(LEASE + timedelta(minutes=1))

    spy, hook = spy_on(instance, stall_the_first)
    # The second Perturbation is still playing when the lease is lost.
    staging = Staging(pause_after=1, pause_seconds=1.0, run=2)

    async with start_worker(spsa_test.token, threads=1, transport=spy, staging=staging) as worker:
        assert await worker.work_once() is None  # dropped
        dropped = await spsa_test.progress()
        assert await worker.work_once() is None  # the same pairs, reissued

    assert dropped.iterations == 0
    lost, reissued = spy.batches
    assert len(recorded_runs(tmp_path)) == 4  # noqa: PLR2004  # two Perturbations, twice
    # The same pairs, under new Perturbations: issued afresh, so their signs are drawn again.
    ranges = [(p["pair_start"], p["pair_count"]) for p in reissued["perturbations"]]
    assert ranges == [(p["pair_start"], p["pair_count"]) for p in lost["perturbations"]]
    lost_ids = {p["id"] for p in lost["perturbations"]}
    assert lost_ids.isdisjoint(p["id"] for p in reissued["perturbations"])
    # Only the reissued Perturbations ever reached the instance, and counted once.
    assert all(
        r["id"] not in lost_ids for report in hook.delivered for r in report["perturbations"]
    )
    assert listed(hook.delivered[-1]) == [issued(p) for p in reissued["perturbations"]]
    state = await spsa_test.progress()
    assert [sample.iteration for sample in state.samples] == [2, 4]
    test = await spsa_test.from_api()
    assert test["state"] == "finished"
    assert test["results"]["pentanomial"] == [0, 0, 2, 0, 2]
