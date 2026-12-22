"""A real worker loop plays an SPSA test's Perturbations.

The worker builds and benches once per Batch, then runs fastchess once per Perturbation,
giving each side's engine its values of the tuned parameters. The first comes with the
Batch and each later one in the reply to the report of the one before, which the worker
sends as soon as that one is whole and waits for. It leaves a Perturbation it didn't finish out of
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

from conftest import edit_instance_defaults, idle_lines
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
    """A worker's outgoing HTTP, keeping each Batch the instance leases it and each
    Perturbation drawn for it, once, and passing every call on through `reports`, a
    `ReportHook`. The replies to the first `lost_replies` reports get lost on the way
    back, after the instance took the report."""

    def __init__(self, reports: ReportHook, lost_replies: int = 0) -> None:
        self._inner = reports
        self._lost_replies = lost_replies
        self.batches: list[dict] = []
        self.perturbations: list[dict] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await self._inner.handle_async_request(request)
        if request.url.path == "/worker/batch":
            if (batch := json.loads(await response.aread())["batch"]) is not None:
                self.batches.append(batch)
                self._drawn(batch["perturbation"])
        elif request.url.path.endswith("/report"):
            self._drawn(json.loads(await response.aread()).get("perturbation"))
            if self._inner.reports <= self._lost_replies:
                raise httpx2.ReadError("the reply was lost", request=request)
        return response

    def _drawn(self, perturbation: dict | None) -> None:
        if perturbation is not None and perturbation not in self.perturbations:
            self.perturbations.append(perturbation)


def spy_on(
    instance: Instance,
    before: Callable[[int, httpx2.Request], httpx2.Response | None] | None = None,
    lost_replies: int = 0,
) -> tuple[BatchSpy, ReportHook]:
    """A `BatchSpy` for a worker, and the `ReportHook` behind it, which calls `before`
    ahead of each report or else lets it through."""
    hook = ReportHook(instance.transport, before or (lambda _n, _request: None))
    return BatchSpy(hook, lost_replies), hook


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


def as_drawn(perturbation: dict) -> dict[str, object]:
    """A Perturbation as a report must name it: its ID and the signs it was drawn with."""
    signs = {p["name"]: p["sign"] for p in perturbation["parameters"]}
    return {"id": perturbation["id"], "signs": signs}


def listed(report: dict) -> list[dict[str, object]]:
    """The Perturbations a report lists, by ID and signs."""
    return [{"id": r["id"], "signs": r["signs"]} for r in report["perturbations"]]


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
    first, second = spy.perturbations
    assert [(p["pair_start"], p["pair_count"]) for p in (first, second)] == [(0, 2), (2, 2)]
    assert [as_drawn(p)["signs"] for p in (first, second)] == [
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
    and 9 at the end. Its games take 6, 1, 1 and 2 seconds: more than one slot's time, as
    the recording played two games at once."""
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)
    spy, _ = spy_on(instance)
    caplog.set_level(logging.INFO, logger="plyforge_worker.worker")

    async with start_worker(spsa_test.token, threads=1, transport=spy) as worker:
        assert await worker.work_once() is None

    (batch,) = spy.batches
    first, second = (p["id"] for p in spy.perturbations)
    assert idle_lines(caplog) == [
        f"Batch {batch['id']}: played Perturbation {first} in 9.0s on 1 slots, "
        "10.0s of games: -11.1% idle",
        f"Batch {batch['id']}: played Perturbation {second} in 9.0s on 1 slots, "
        "10.0s of games: -11.1% idle",
    ]


async def test_automatic_perturbations_cover_twice_the_batchs_concurrency(
    spsa_test: SpsaTest, start_worker: StartWorker
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=None)
    spy, _ = spy_on(spsa_test.instance)

    async with start_worker(spsa_test.token, threads=2, transport=spy) as worker:
        assert await worker.work_once() is None

    (_batch,) = spy.batches
    # One game slot, whatever the worker has, so each Perturbation covers two pairs.
    assert [(p["pair_start"], p["pair_count"]) for p in spy.perturbations] == [(0, 2), (2, 2)]
    state = await spsa_test.progress()
    assert [sample.iteration for sample in state.samples] == [2, 4]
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

    first, second = spy.perturbations
    assert [listed(report) for report in hook.delivered] == [
        [as_drawn(first)],
        [as_drawn(first), as_drawn(second)],
    ]
    prompt = hook.delivered[0]
    assert {k: prompt[k] for k in ("finished", *TWO_ROUNDS)} == {"finished": "0-1", **TWO_ROUNDS}
    assert prompt["perturbations"] == [{**as_drawn(first), **TWO_ROUNDS}]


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

    first, second = spy.perturbations  # the third is never drawn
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
        assert listed(report) == [as_drawn(first)]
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

    first, _ = spy.perturbations
    # The failed run logs no time: only the first Perturbation's run does.
    assert [line.split(" in ")[0] for line in idle_lines(caplog)] == [
        f"Batch {spy.batches[0]['id']}: played Perturbation {first['id']}"
    ]
    assert hook.delivered
    assert {report["finished"] for report in hook.delivered} == {"0-1"}
    assert listed(hook.delivered[-1]) == [as_drawn(first)]
    state = await spsa_test.progress()
    assert state.iterations == 2  # noqa: PLR2004  # the first Perturbation's pairs
    test = await spsa_test.from_api()
    assert test["state"] == "running"
    assert test["results"]["pentanomial"] == TWO_ROUNDS["pentanomial"]


async def test_lost_reports_are_retried_before_the_next_perturbation_is_played(
    instance: Instance, spsa_test: SpsaTest, start_worker: StartWorker, tmp_path: Path
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)
    lost = 2
    runs_when_reported: list[int] = []

    def lose_the_first(n: int, request: httpx2.Request) -> None:
        runs_when_reported.append(len(recorded_runs(tmp_path)))
        if n <= lost:
            lose(request)

    spy, flaky = spy_on(instance, lose_the_first)

    async with start_worker(spsa_test.token, threads=1, transport=spy) as worker:
        assert await worker.work_once() is None

    # Nothing plays until the first Perturbation's report got in, at the third try.
    assert runs_when_reported == [1, 1, 1, 2]
    first, second = spy.perturbations
    assert [listed(report) for report in flaky.delivered] == [
        [as_drawn(first)],
        [as_drawn(first), as_drawn(second)],
    ]
    state = await spsa_test.progress()
    assert [sample.iteration for sample in state.samples] == [2, 4]  # each applied once
    test = await spsa_test.from_api()
    assert test["state"] == "finished"
    assert test["results"]["pentanomial"] == [0, 0, 2, 0, 2]


async def test_a_lost_reply_is_asked_for_again_and_brings_the_same_next_perturbation(
    instance: Instance, spsa_test: SpsaTest, start_worker: StartWorker, tmp_path: Path
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)
    spy, hook = spy_on(instance, lost_replies=1)

    async with start_worker(spsa_test.token, threads=1, transport=spy) as worker:
        assert await worker.work_once() is None

    # Drawn once, though two replies carried it, and played once with its values.
    first, second = spy.perturbations
    assert [listed(report) for report in hook.delivered] == [
        [as_drawn(first)],
        [as_drawn(first)],
        [as_drawn(first), as_drawn(second)],
    ]
    _, played = recorded_runs(tmp_path)
    aggression, _ = second["parameters"]
    assert f"option.Aggression={aggression['dev']}" in engine_options(played)[0]
    state = await spsa_test.progress()
    assert [sample.iteration for sample in state.samples] == [2, 4]
    assert (await spsa_test.from_api())["state"] == "finished"


async def test_a_report_in_flight_as_a_perturbation_ends_doesnt_have_it_played_again(
    instance: Instance,
    spsa_test: SpsaTest,
    start_worker: StartWorker,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A regular report leaves during the first Perturbation and is answered only once that
    one is whole, so its reply still names the first as the one to play."""
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)
    caplog.set_level(logging.INFO, logger="plyforge_worker.worker")
    held: list[dict] = []
    ended = anyio.Event()

    class RunEnds(logging.Handler):
        """Sets `ended` once the worker logs a run's idle time, as it does when one ends."""

        def emit(self, record: logging.LogRecord) -> None:
            if "% idle" in record.getMessage():
                ended.set()

    class HoldAReport(httpx2.AsyncBaseTransport):
        """Holds the first report sent during a run until the run has ended."""

        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/report") and recorded_runs(tmp_path) and not held:
                held.append(json.loads(request.content))
                await ended.wait()
            return await instance.transport.handle_async_request(request)

    hook = ReportHook(HoldAReport(), lambda _n, _request: None)
    spy = BatchSpy(hook)
    # Many report intervals, so a report leaves during the first run.
    staging = Staging(pause_after=1, pause_seconds=1.0, run=1)
    log = logging.getLogger("plyforge_worker.worker")
    run_ends = RunEnds()
    log.addHandler(run_ends)

    try:
        async with start_worker(
            spsa_test.token, threads=1, transport=spy, staging=staging
        ) as worker:
            worker.report_interval = 0.1
            with anyio.fail_after(30):
                assert await worker.work_once() is None
    finally:
        log.removeHandler(run_ends)

    first, second = spy.perturbations
    assert [report["perturbations"] for report in held] == [[]]
    assert len(recorded_runs(tmp_path)) == 2  # noqa: PLR2004  # each played once
    assert listed(hook.delivered[-1]) == [as_drawn(first), as_drawn(second)]
    assert (await spsa_test.from_api())["state"] == "finished"


async def test_a_late_report_drops_the_batch_and_its_pairs_return_with_new_perturbations(
    instance: Instance, spsa_test: SpsaTest, start_worker: StartWorker, tmp_path: Path
) -> None:
    await spsa_test.start(iterations=4, pairs_per_perturbation=2)

    def stall_the_first(n: int, _: httpx2.Request) -> None:
        if n == 1:  # the first Perturbation's report arrives after the lease ran out
            instance.clock.advance(LEASE + timedelta(minutes=1))

    spy, hook = spy_on(instance, stall_the_first)

    async with start_worker(spsa_test.token, threads=1, transport=spy) as worker:
        assert await worker.work_once() is None  # dropped
        dropped = await spsa_test.progress()
        assert await worker.work_once() is None  # the same pairs, reissued

    assert dropped.iterations == 0
    lost, *reissued = spy.perturbations
    # The lost Batch's second Perturbation was never drawn or played.
    assert len(recorded_runs(tmp_path)) == 3  # noqa: PLR2004  # the lost one and two reissued
    # The same pairs, under new Perturbations: drawn afresh.
    assert [(p["pair_start"], p["pair_count"]) for p in reissued] == [(0, 2), (2, 2)]
    # Only the reissued Perturbations ever reached the instance, and counted once.
    assert lost["id"] not in {r["id"] for report in hook.delivered for r in report["perturbations"]}
    assert listed(hook.delivered[-1]) == [as_drawn(p) for p in reissued]
    state = await spsa_test.progress()
    assert [sample.iteration for sample in state.samples] == [2, 4]
    test = await spsa_test.from_api()
    assert test["state"] == "finished"
    assert test["results"]["pentanomial"] == [0, 0, 2, 0, 2]
