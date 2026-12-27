"""The worker side of the instance: tokens, hello, handing out Batches and reports."""

import math
import secrets
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from http import HTTPStatus
from importlib.metadata import version
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select, update

from plyforge import audit, chunks, fairness, models, pace, stats, tuning
from plyforge.books import BookSnapshot
from plyforge.builds import BuildSnapshot
from plyforge.credentials import credential_for
from plyforge.defaults import draw_rule, resign_rule
from plyforge.eligibility import Requirements, concurrency, pins_of, unmet
from plyforge.problems import Problem
from plyforge.security import keyed_hash, new_token
from plyforge.time_control import plays_on_time, scaled_time_control
from plyforge_protocol import (
    PROTOCOL_VERSION,
    WORKER_TOKEN_PREFIX,
    Batch,
    BatchOffer,
    BatchRequest,
    BenchFailure,
    BenchReply,
    BenchReport,
    BenchResult,
    BookFormat,
    BookSpec,
    BookVariant,
    BuildFailure,
    BuildSpec,
    Capabilities,
    Compiled,
    CpuSet,
    DatagenBatch,
    Disabled,
    FileFailure,
    Hello,
    LeasedChunk,
    NetworkSpec,
    PairResults,
    Perturbation,
    PlayBatch,
    ProblemType,
    Report,
    ReportReply,
    StopBatch,
    Termination,
    Welcome,
    format_pair_ranges,
    in_list_order,
    parse_pair_ranges,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from pydantic import JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.audit import Auditor
    from plyforge.fairness import WorkId
    from plyforge.services import Services

    type AnyBatch = models.Batch | models.DatagenBatch

SERVER_VERSION = version("plyforge")
# A Batch's lease lasts this long after it is handed out or last reported on.
LEASE = timedelta(minutes=5)
# A worker whose time forfeits on a test pass this share of its games there is Blocked,
# once it has played at least MIN_TIME_FORFEIT_GAMES there: fewer say little about it.
MAX_TIME_FORFEIT_SHARE = 0.05
MIN_TIME_FORFEIT_GAMES = 50
# How long an idle worker waits before asking for work again, before jitter.
IDLE_RETRY_SECONDS = 30.0
# How long a disabled worker waits before asking again, before jitter.
DISABLED_RETRY_SECONDS = 300.0
# A slot that benched more than this share below the worker's fastest is slow, and a
# worker with a slow slot has uneven speed.
UNEVEN_SPEED = 0.15

_random = secrets.SystemRandom()
# The largest Postgres integer.
_MAX_INT = 2**31 - 1
# Pair numbers are Postgres integers: a test with no maximum ends here.
_LAST_PAIR = _MAX_INT
# The advisory lock offers take turns under; any constant no other lock uses.
_OFFER_LOCK = 0x504C59  # "PLY"


async def inactive_since(db: AsyncSession, now: datetime) -> datetime:
    """The time before which a worker last seen is offline, by the instance's inactive
    threshold."""
    settings = await db.get_one(models.InstanceSettings, 1)
    return now - timedelta(minutes=settings.inactive_minutes)


def new_worker_token() -> str:
    return WORKER_TOKEN_PREFIX + new_token()


def worker_token_hash(services: Services, token: str) -> bytes:
    return keyed_hash(services.session_secret, token)


async def say_hello(
    db: AsyncSession,
    services: Services,
    token: models.WorkerToken,
    worker_id: uuid.UUID,
    hello: Hello,
) -> tuple[Welcome, list[WorkId]]:
    """Record the worker, creating it the first time its UUID is seen.

    A hello is a restart, so it clears the worker's Blocks, from tests and Datagen runs, and
    its time forfeits so far no longer count toward one. Returns the welcome and the
    tests and Datagen runs it was Blocked from."""
    now = services.clock.now()
    unblocked = await db.scalars(
        delete(models.TestBlock)
        .where(models.TestBlock.worker_id == worker_id)
        .returning(models.TestBlock.test_id)
    )
    test_ids = list(unblocked.all())
    tests = (await db.scalars(select(models.Test).where(models.Test.id.in_(test_ids)))).all()
    for test in tests:
        audit.record_test_event(
            db,
            now,
            models.AuditAction.TEST_WORKER_UNBLOCKED,
            test,
            {"worker_id": str(worker_id), "worker": hello.name, "by": "restart"},
        )
    runs = await _clear_datagen_blocks(db, worker_id, hello.name, now)
    await reset_time_loss_counts(db, worker_id)
    worker = await db.get(models.Worker, worker_id)
    new = worker is None
    if worker is None:
        worker = models.Worker(id=worker_id, created_at=now)
        db.add(worker)
    if not new and _slots(worker) != _slots_of(hello.capabilities):
        worker.slot_nps = None  # benched on other slots
    worker.name = hello.name
    worker.token_id = token.id
    worker.version = hello.version
    worker.protocol_version = PROTOCOL_VERSION
    worker.capabilities = hello.capabilities.model_dump(mode="json")
    mark_seen(worker, now)
    if new:
        audit.record(
            db,
            now,
            models.AuditAction.WORKER_REGISTERED,
            audit.of_worker(worker),
            actor=await db.get_one(models.User, token.user_id),
            details={"token": token.label},
        )
    unblocked_from = [work.work for work in (*tests, *runs)]
    await db.commit()
    welcome = Welcome(
        server_version=SERVER_VERSION,
        protocol_version=PROTOCOL_VERSION,
        retry_after=IDLE_RETRY_SECONDS,
    )
    return welcome, unblocked_from


async def _clear_datagen_blocks(
    db: AsyncSession, worker_id: uuid.UUID, name: str, now: datetime
) -> Sequence[models.DatagenRun]:
    """Clear the restarted worker's Blocks from Datagen runs, noting each in its run's
    History. Returns the runs."""
    unblocked = await db.scalars(
        delete(models.DatagenBlock)
        .where(models.DatagenBlock.worker_id == worker_id)
        .returning(models.DatagenBlock.run_id)
    )
    found = await db.scalars(
        select(models.DatagenRun).where(models.DatagenRun.id.in_(unblocked.all()))
    )
    runs = found.all()
    for run in runs:
        audit.record_datagen_run_event(
            db,
            now,
            models.AuditAction.DATAGEN_RUN_WORKER_UNBLOCKED,
            run,
            {"worker_id": str(worker_id), "worker": name, "by": "restart"},
        )
    return runs


def _slots_of(capabilities: Capabilities) -> tuple[int, list[int] | None]:
    """A worker's game slots: how many, and the CPUs they are pinned to."""
    return capabilities.threads, capabilities.cpu_list


def _slots(worker: models.Worker) -> tuple[int, list[int] | None]:
    return _slots_of(Capabilities.model_validate(worker.capabilities))


async def reset_time_loss_counts(
    db: AsyncSession, worker_id: uuid.UUID, test_id: int | None = None
) -> None:
    """Leave the worker's Batches so far, on one test or all, out of its time-loss count:
    neither their games nor their time forfeits count any more, so a restart or Retry
    starts the count afresh."""
    conditions = [models.Batch.worker_id == worker_id, ~models.Batch.time_loss_count_reset]
    if test_id is not None:
        conditions.append(models.Batch.test_id == test_id)
    await db.execute(update(models.Batch).where(*conditions).values(time_loss_count_reset=True))


def block_not_found(worker_id: uuid.UUID, work: str) -> Problem:
    """No Block of the worker's from `work`, such as `test 7`."""
    return Problem(
        HTTPStatus.NOT_FOUND,
        "block-not-found",
        f"No worker {worker_id} is Blocked from {work}.",
    )


async def retry_blocks(
    db: AsyncSession,
    auditor: Auditor,
    worker: models.Worker,
    blocked: Sequence[tuple[models.TestBlock, models.Test]],
) -> None:
    """Clear the worker's Blocks on their tests, so it may be given their Batches again:
    each is recorded in its test's History, and the worker's time-loss count there
    starts afresh. The caller commits, then tells the event streams."""
    for block, test in blocked:
        await db.delete(block)
        auditor.test_change(
            models.AuditAction.TEST_WORKER_UNBLOCKED,
            test,
            details={"worker_id": str(worker.id), "worker": worker.name, "by": "retry"},
        )
        await reset_time_loss_counts(db, worker.id, test.id)


@dataclass(frozen=True)
class SlotBench:
    """A worker's latest bench speed on each slot: their mean, the slowest slot's
    shortfall from the fastest as a fraction, and which slots are slow."""

    nps: list[float]
    mean: float
    spread: float
    slow: list[bool]

    @classmethod
    def of(cls, nps: list[float]) -> SlotBench:
        fastest = max(nps)
        return cls(
            nps=nps,
            mean=sum(nps) / len(nps),
            spread=(fastest - min(nps)) / fastest,
            slow=[n < fastest * (1 - UNEVEN_SPEED) for n in nps],
        )

    @property
    def uneven(self) -> bool:
        return any(self.slow)


def slot_bench(worker: models.Worker) -> SlotBench | None:
    """The worker's latest bench speeds; None before it benches on its current slots."""
    return SlotBench.of(worker.slot_nps) if worker.slot_nps else None


def _slot_speeds(
    worker: models.Worker, test: models.Test, batch: models.Batch, speeds: list[float]
) -> list[float]:
    """The worker's latest bench speed on each game slot, once the Batch benched its own
    at `speeds`. A Lane of one slot replaces that slot's. Until every slot has benched, or
    where the Lane's CPUs aren't known, it goes after the latest others."""
    capabilities = Capabilities.model_validate(worker.capabilities)
    slots = concurrency(capabilities, Requirements.of_test(test))
    known = list(worker.slot_nps or [])
    cpus, lane = capabilities.cpu_list or [], batch.lane_cpus or []
    if len(known) == slots and lane and lane[0] in cpus:
        first = cpus.index(lane[0]) // len(lane)
        if first + len(speeds) <= slots:
            return known[:first] + speeds + known[first + len(speeds) :]
    return (known + speeds)[-slots:]


def pairs_per_slot(test: models.Test, played: pace.Played, slots: int, batch_minutes: int) -> int:
    """The whole pairs one of the `slots` game slots of a worker that has `played` so much of
    the test plays of it in about `batch_minutes`, at its pace per slot there
    (`pace.worker_pace`); at least one. Before the worker reports any pairs of the test, that
    is the nominal pace."""
    rate = pace.worker_pace(test, played, slots)
    # One division, so a pace that fills the Batch exactly isn't rounded a pair short.
    return max(1, math.floor(batch_minutes * 60 * rate.pairs / rate.slot_seconds))


async def note_refused_protocol(
    db: AsyncSession,
    services: Services,
    token: models.WorkerToken,
    worker_id: str,
    sent: str,
) -> uuid.UUID | None:
    """Note that the worker `worker_id` called with `token` and protocol version `sent`,
    which the instance refuses, so the Workers table shows it connected but needing an
    upgrade. Only a worker that said hello with `token` counts. Returns the worker's ID
    if that changed its row."""
    try:
        protocol_version = int(sent)
        worker = await db.get(models.Worker, uuid.UUID(worker_id))
    except ValueError:
        return None
    if worker is None or worker.token_id != token.id or not 0 <= protocol_version <= _MAX_INT:
        return None
    changed = worker.protocol_version != protocol_version
    worker.protocol_version = protocol_version
    mark_seen(worker, services.clock.now())
    await db.commit()
    return worker.id if changed else None


def mark_seen(worker: models.Worker, now: datetime) -> None:
    """Note that the worker called now, so it is online again if it had gone offline."""
    worker.last_seen_at = now
    worker.offline_announced = False


async def announce_offline(db: AsyncSession, services: Services) -> None:
    """Tell webhooks of each worker that has gone unseen past the instance's inactive
    threshold since it was last seen, once."""
    since = await inactive_since(db, services.clock.now())
    gone = await db.scalars(
        select(models.Worker)
        .where(models.Worker.last_seen_at <= since, ~models.Worker.offline_announced)
        .with_for_update(skip_locked=True)
    )
    for worker in gone.all():
        worker.offline_announced = True
        await services.webhooks.emit(db, models.WebhookEventType.WORKER_OFFLINE, worker=worker)
    await db.commit()


async def extend_leases_after_downtime(db: AsyncSession, services: Services) -> int:
    """Give every lease that ran out while the instance was down one more lease period.

    The instance was last up when it last heard from a worker: a live lease's worker
    reports well within the lease, and handing out or reporting on a Batch stamps the
    worker, even on a report refused because its lease ran out. Leases that ran out
    before then ran out while the instance was up; their workers had the chance to
    report and didn't. So did a lease that ran out at that very moment, when its pairs
    may have just been reissued. Returns how many leases were extended.
    """
    now = services.clock.now()
    last_up = await db.scalar(select(func.max(models.Worker.last_seen_at)))
    if last_up is None:
        return 0
    count = 0
    # A datagen lease that was ended didn't run out: someone may have ended its run since a
    # worker last called. A closed test's leases are marked ended but run on.
    for batch, ran_out in (
        (models.Batch, []),
        (models.DatagenBatch, [models.DatagenBatch.ended.is_(None)]),
    ):
        extended = await db.scalars(
            update(batch)
            .where(batch.lease_expires_at > last_up, batch.lease_expires_at < now, *ran_out)
            .values(lease_expires_at=now + LEASE)
            .returning(batch.id)
        )
        count += len(extended.all())
    await db.commit()
    return count


def _build_spec(engine: models.Engine, side: models.Side, test: models.Test) -> BuildSpec:
    """How to build one side of a test, as it was set up when the test was created, with
    the Engine's read credential where the side's repo is on the credential's host."""
    dev = side == models.Side.DEV
    build = BuildSnapshot.stored(test.dev_build if dev else test.base_build)
    return _spec_of_commit(
        engine,
        build,
        url=test.dev_repo_url if dev else test.base_repo_url,
        ref=test.dev_ref if dev else test.base_ref,
        sha=test.dev_sha if dev else test.base_sha,
        network=_network_spec(test, side),
    )


def _spec_of_commit(  # noqa: PLR0913  # a commit, how it builds and with which Network
    engine: models.Engine,
    build: BuildSnapshot,
    *,
    url: str,
    ref: str,
    sha: str,
    network: NetworkSpec | None,
) -> BuildSpec:
    return BuildSpec(
        engine=engine.slug,
        repo_url=url,
        credential=credential_for(engine, url),
        ref=ref,
        sha=sha,
        build_dir=build.build_dir,
        make_targets=list(build.make_targets),
        make_variables=list(build.make_variables),
        compilers=list(build.compilers),
        cpu_flags=in_list_order(build.cpu_flags),
        network=network,
    )


def _network_spec(test: models.Test, side: models.Side) -> NetworkSpec | None:
    """The Network one side of a test builds with, as its snapshot names it; None when
    it has none, or its Build profile sets no variable for one, as for an engine that
    bundles its own."""
    dev = side == models.Side.DEV
    sha256 = test.dev_network_sha256 if dev else test.base_network_sha256
    return _network_for_build(
        sha256, BuildSnapshot.stored(test.dev_build if dev else test.base_build)
    )


def _network_for_build(sha256: str | None, build: BuildSnapshot) -> NetworkSpec | None:
    variable = build.network_make_variable
    if sha256 is None or variable is None:
        return None
    return NetworkSpec(sha256=sha256, make_variable=variable)


def batch_files(test: models.Test) -> list[str]:
    """The SHA-256 of each file a test's snapshot plays with, each once: its Book and
    the Network each side builds with, those it has."""
    book = _book_spec(test)
    networks = [_network_spec(test, side) for side in models.Side]
    files = [book, *networks]
    return list(dict.fromkeys(file.sha256 for file in files if file is not None))


def _book_spec(test: models.Test) -> BookSpec | None:
    """The test's Book as its snapshot names it, for its Batches to play from."""
    if test.book is None:
        return None
    book = BookSnapshot.stored(test.book)
    return BookSpec(
        sha256=book.sha256,
        format=BookFormat(book.format),
        variant=BookVariant(book.variant),
        plies=book.plies,
    )


def _batch_pairs(batch: models.Batch) -> range:
    return range(batch.pair_start, batch.pair_start + batch.pair_count)


def _pair_set(ranges: str) -> set[int]:
    return {n for pairs in parse_pair_ranges(ranges) for n in pairs}


@dataclass(frozen=True)
class _Claims:
    """The claims on a test's pairs from `start`, below which every pair is finished, up to
    `last`: what the Batches that reach past it hold."""

    start: int
    last: int
    # The pairs no new Batch may take: every pair of a live lease, and the finished pairs
    # of an expired one. The rest go to the next Batch.
    claimed: list[range]
    # Each finished run of pairs, of live leases too.
    finished: list[range]
    # Every pair of each expired Batch.
    expired: list[range]

    def settled(self) -> int:
        """The first pair not finished."""
        return _reach(self.start, self.finished)

    def first_free(self, limit: int) -> range | None:
        """Up to `limit` contiguous unclaimed pairs, lowest first, never past the test's end
        or the end of an expired Batch they belonged to."""
        start = _reach(self.start, self.claimed)
        ends = [pairs.start for pairs in self.claimed if pairs.start > start]
        # Pairs of an expired Batch go out again within its range, never merged with others.
        ends += [pairs.stop for pairs in self.expired if start in pairs]
        stop = min([*ends, self.last, start + limit])
        return range(start, stop) if start < stop else None


def _reach(start: int, runs: Iterable[range]) -> int:
    """The first number from `start` in none of `runs`."""
    for run in sorted(runs, key=lambda run: run.start):
        if run.start > start:
            break
        start = max(start, run.stop)
    return start


async def _claims(db: AsyncSession, test: models.Test, now: datetime) -> _Claims:
    batch = models.Batch
    rows = await db.execute(
        select(batch.pair_start, batch.pair_count, batch.lease_expires_at, batch.finished).where(
            batch.test_id == test.id, batch.pair_start + batch.pair_count > test.pairs_settled
        )
    )
    claims = _Claims(
        start=test.pairs_settled,
        last=_LAST_PAIR if test.pairs is None else test.pairs,
        claimed=[],
        finished=[],
        expired=[],
    )
    for pair_start, pair_count, lease_expires_at, finished in rows:
        pairs, done = range(pair_start, pair_start + pair_count), parse_pair_ranges(finished)
        claims.finished.extend(done)
        if now < lease_expires_at:
            claims.claimed.append(pairs)
        else:
            claims.claimed.extend(done)
            claims.expired.append(pairs)
    return claims


async def _threads_playing(
    db: AsyncSession, worker: models.Worker, now: datetime
) -> Counter[WorkId]:
    """The threads of the workers other than `worker` playing each piece of work now: each
    Batch being played counts as its Lane's threads, idle ones included."""
    threads: Counter[WorkId] = Counter()
    for batch in await pace.batches_playing(db, now):
        if batch.worker_id != worker.id:
            threads[batch.work] += batch.lane_threads
    for batch in await pace.datagen_batches_playing(db, now):
        if batch.worker_id != worker.id:
            threads[batch.work] += batch.lane_threads
    return threads


async def disabled_notice(db: AsyncSession, worker: models.Worker) -> Disabled | None:
    """Who disabled the worker and why, as the worker is told; None while it is enabled."""
    if worker.disabled_by_id is None or worker.disabled_reason is None:
        return None
    by = await db.get_one(models.User, worker.disabled_by_id)
    return Disabled(by=by.username, reason=worker.disabled_reason)


def _free_cpus(capabilities: Capabilities, free: CpuSet) -> CpuSet:
    """The CPUs a worker says are free, in the order it plays on them. Refuses ones its
    latest hello didn't give: it must say hello again."""
    mine = capabilities.cpu_list
    named = set(free.cpu_list or ())
    if (
        free.threads > capabilities.threads
        or (mine is None) != (free.cpu_list is None)
        or not named <= set(mine or ())
    ):
        raise Problem(
            HTTPStatus.CONFLICT,
            ProblemType.HELLO_REQUIRED,
            "The free CPUs aren't among those the worker's latest hello gave; say hello again.",
        )
    if mine is None:
        return free
    return CpuSet(threads=free.threads, cpu_list=[cpu for cpu in mine if cpu in named])


@dataclass(frozen=True)
class _Lane:
    """The CPUs a Batch takes, and the games it plays on them at once."""

    cpus: CpuSet
    concurrency: int


def _lane_for(test: models.Test, capabilities: Capabilities, free: CpuSet) -> _Lane | None:
    """The Lane a Batch of the test takes of a worker's `free` CPUs, the worker playing
    the test on all the others. An SPSA test's is one game's CPUs, never more Lanes than
    the games its CPUs and memory for Hash allow; any other's is every CPU the worker
    has. None when there is no such Lane now.

    The Lanes it plays are counted by what it says is free, not by its live Batches: a
    Lane whose lease ran out may play on, and its Hash is still in memory."""
    requirements = Requirements.of_test(test)
    slots = concurrency(capabilities, requirements)
    if test.spsa is None:
        return _Lane(free, slots) if free.threads == capabilities.threads else None
    playing = (capabilities.threads - free.threads) // requirements.threads
    if playing >= slots or free.threads < requirements.threads:
        return None
    return _Lane(free.first(requirements.threads), 1)


async def _lock_open_test(
    db: AsyncSession, test_id: int, worker_id: uuid.UUID
) -> models.Test | None:
    """The test, locked and read again: a report may have finished it, or Blocked the
    worker from it, since it was read. None if so."""
    test = await db.scalar(
        select(models.Test)
        .where(models.Test.id == test_id, models.Test.state.in_(models.OPEN_STATES))
        .with_for_update(of=models.Test)
        .execution_options(populate_existing=True)
    )
    if test is None or any(block.worker_id == worker_id for block in test.blocks):
        return None
    return test


async def _disabled_offer(
    db: AsyncSession, worker: models.Worker, now: datetime
) -> BatchOffer | None:
    """What a disabled worker is offered: no Batch, and to ask again in about 5 minutes.
    None while it is enabled, as read again here."""
    await db.refresh(worker)
    if (disabled := await disabled_notice(db, worker)) is None:
        return None
    mark_seen(worker, now)
    await db.commit()
    return BatchOffer(
        retry_after=DISABLED_RETRY_SECONDS * _random.uniform(0.9, 1.1), disabled=disabled
    )


@dataclass(frozen=True)
class _Asking:
    """A worker asking for a Batch: what it can do, the CPUs free now, and the Batches it
    left, which a new lease supersedes."""

    worker: models.Worker
    capabilities: Capabilities
    free: CpuSet
    left: Sequence[AnyBatch]
    batch_minutes: int
    now: datetime


async def _offered_tests(
    db: AsyncSession, worker: models.Worker, capabilities: Capabilities, now: datetime
) -> list[models.Test]:
    """The open tests with free pairs that the worker can play and isn't Blocked from."""
    blocked = select(models.TestBlock.test_id).where(models.TestBlock.worker_id == worker.id)
    open_tests = await db.scalars(
        select(models.Test).where(
            models.Test.state.in_(models.OPEN_STATES), models.Test.id.not_in(blocked)
        )
    )
    pins = pins_of(worker)
    return [
        test
        for test in open_tests.all()
        if not unmet(capabilities, Requirements.of_test(test), pins)
        and (await _claims(db, test, now)).first_free(1) is not None
    ]


async def _offered_runs(
    db: AsyncSession, worker: models.Worker, capabilities: Capabilities
) -> list[models.DatagenRun]:
    """The open Datagen runs the worker can build and isn't Blocked from. One always has
    free Chunks."""
    blocked = select(models.DatagenBlock.run_id).where(models.DatagenBlock.worker_id == worker.id)
    open_runs = await db.scalars(
        select(models.DatagenRun).where(
            models.DatagenRun.state.in_(models.OPEN_STATES), models.DatagenRun.id.not_in(blocked)
        )
    )
    pins = pins_of(worker)
    return [
        run
        for run in open_runs.all()
        if not unmet(capabilities, Requirements.of_datagen_run(run), pins)
    ]


async def offer_batch(
    db: AsyncSession, services: Services, worker: models.Worker, request: BatchRequest
) -> BatchOffer:
    """Lease the worker, on a Lane of its free CPUs, the lowest free pairs of the test, or
    Chunks of the Datagen run, that the fairness rule picks among those with some free,
    leaving out the work it is Blocked from or can't play. Should a report
    finish that first, the next in the rule's order is leased instead.

    A worker plays one piece of work at a time: until all its CPUs are free and it names no
    live Batch as playing, it is leased only more of the test its other Lanes play, and only
    while the rule still picks that one.
    The lease supersedes the Batches the request doesn't name as playing.

    Offers take turns, so each ranks the work with every earlier offer's lease in
    place. Reports don't wait for offers; an offer waits for a report's lock on a test or
    run rather than skip it, so busy work never loses a worker to a lower priority.
    Another Lane of the worker may be reporting, so like a report this writes the
    worker's row only once it holds the work's lock.

    A disabled worker gets no Batch, and is told to ask again in about 5 minutes."""
    await db.execute(select(func.pg_advisory_xact_lock(_OFFER_LOCK)))
    now = services.clock.now()
    # Checked once offers take turns: it may have been disabled while this waited.
    if (disabled := await _disabled_offer(db, worker, now)) is not None:
        return disabled
    settings = await db.get_one(models.InstanceSettings, 1)
    capabilities = Capabilities.model_validate(worker.capabilities)
    free = _free_cpus(capabilities, request.free)
    threads = await _threads_playing(db, worker, now)
    current = await pace.current_work(db, worker.id)
    offered: list[models.Test | models.DatagenRun] = [
        *await _offered_tests(db, worker, capabilities, now),
        *await _offered_runs(db, worker, capabilities),
    ]
    candidates = [
        fairness.Candidate(work.work, work.priority, work.throughput, threads[work.work])
        for work in offered
    ]
    order = fairness.offer_order(candidates, capabilities.threads, current)
    live: list[AnyBatch] = [
        *await pace.batches_playing(db, now, worker_ids=[worker.id]),
        *await pace.datagen_batches_playing(db, now, worker_id=worker.id),
    ]
    playing = [batch for batch in live if batch.id in request.playing]
    if playing or free.threads < capabilities.threads:
        # Other Lanes play, even if the instance no longer counts their Batches.
        order = [work for work in order[:1] if any(b.work == work for b in playing)]
    asking = _Asking(
        worker=worker,
        capabilities=capabilities,
        free=free,
        left=[batch for batch in live if batch not in playing],
        batch_minutes=settings.batch_minutes,
        now=now,
    )
    for work in order:
        match work.kind:
            case fairness.WorkKind.TEST:
                offer = await _offer_pairs(db, services, asking, work.id)
            case fairness.WorkKind.DATAGEN:
                offer = await _offer_chunks(db, asking, work.id)
        if offer is not None:
            return offer
    mark_seen(worker, now)
    await db.commit()
    return BatchOffer(retry_after=IDLE_RETRY_SECONDS * _random.uniform(0.8, 1.2))


async def _offer_pairs(
    db: AsyncSession, services: Services, asking: _Asking, test_id: int
) -> BatchOffer | None:
    """A Batch of the test, or what a disabled worker is offered; None if the test can't
    lease one now after all."""
    worker, now = asking.worker, asking.now
    test = await _lock_open_test(db, test_id, worker.id)
    if test is None:
        return None
    # Again, now that another Lane's report can't be ending the worker's leases here.
    if (disabled := await _disabled_offer(db, worker, now)) is not None:
        return disabled
    lane = _lane_for(test, asking.capabilities, asking.free)
    if lane is None:
        return None
    slots = lane.concurrency
    each = await pace.played(db, [test.id], [worker.id])
    played = each.get((test.id, worker.id), pace.Played())
    limit = slots * pairs_per_slot(test, played, slots, asking.batch_minutes)
    if test.spsa is not None:
        limit = tuning.batch_pairs(test.spsa, limit)
    claims = await _claims(db, test, now)
    test.pairs_settled = claims.settled()
    pairs = claims.first_free(limit)
    if pairs is None:
        return None
    await _supersede(db, asking.left)
    batch = models.Batch(
        test_id=test.id,
        worker_id=worker.id,
        pair_start=pairs.start,
        pair_count=len(pairs),
        concurrency=slots,
        lane_threads=lane.cpus.threads,
        lane_cpus=lane.cpus.cpu_list,
        created_at=now,
        lease_expires_at=now + LEASE,
        results=PairResults.empty(),
        endings={},
    )
    mark_seen(worker, now)
    return await _lease(db, services, test, batch, lane.cpus)


async def _offer_chunks(db: AsyncSession, asking: _Asking, run_id: int) -> BatchOffer | None:
    """A Batch of the Datagen run's Chunks, on every CPU the worker has, or what a disabled
    worker is offered; None if the run or the worker can't take one now after all."""
    worker, now, lane = asking.worker, asking.now, asking.free
    run = await db.scalar(
        select(models.DatagenRun)
        .where(models.DatagenRun.id == run_id, models.DatagenRun.state.in_(models.OPEN_STATES))
        .with_for_update(of=models.DatagenRun)
        .execution_options(populate_existing=True)
    )
    if run is None:
        return None
    # Again, as for a test: a Chunk's upload may have been ending the worker's leases here.
    if (disabled := await _disabled_offer(db, worker, now)) is not None:
        return disabled
    # Such an upload, or a bench or failure, may have Blocked the worker meanwhile.
    if await db.get(models.DatagenBlock, (run.id, worker.id)) is not None:
        return None
    if lane.threads < asking.capabilities.threads:
        return None
    limit = await chunks.batch_chunks(db, run, worker.id, lane.threads, asking.batch_minutes)
    await _supersede(db, asking.left)
    batch = models.DatagenBatch(
        run_id=run.id,
        worker_id=worker.id,
        chunks=await chunks.free_chunks(db, run, now, limit),
        lane_threads=lane.threads,
        lane_cpus=lane.cpu_list,
        created_at=now,
        lease_expires_at=now + LEASE,
    )
    db.add(batch)
    run.state = models.TestState.RUNNING
    mark_seen(worker, now)
    await db.flush()  # the Batch gets its ID
    build = BuildSnapshot.stored(run.build)
    network = _network_for_build(run.network_sha256, build)
    offer = DatagenBatch(
        id=batch.id,
        run_id=run.id,
        lane=lane,
        build=_spec_of_commit(
            run.engine, build, url=run.repo_url, ref=run.ref, sha=run.sha, network=network
        ),
        command=run.command,
        extra_args=run.extra_args,
        games_per_chunk=run.games_per_chunk,
        chunks=[LeasedChunk(index=i, seed=chunks.seed(run.id, i)) for i in batch.chunks],
        lease_seconds=LEASE.total_seconds(),
        files=[] if network is None else [network.sha256],
    )
    await db.commit()
    return BatchOffer(batch=offer)


async def _supersede(db: AsyncSession, batches: Iterable[AnyBatch]) -> None:
    """Note that their worker left the Batches for a newer one."""
    if ids := [batch.id for batch in batches]:
        for batch in (models.Batch, models.DatagenBatch):
            await db.execute(update(batch).where(batch.id.in_(ids)).values(superseded=True))


async def _lease(
    db: AsyncSession, services: Services, test: models.Test, batch: models.Batch, lane: CpuSet
) -> BatchOffer:
    """Store the Batch and offer it, to play on `lane`. An SPSA test's is split into
    Perturbations, with only the first drawn."""
    if test.spsa is not None:
        batch.perturbations = tuning.split(test.spsa, _batch_pairs(batch))
    db.add(batch)
    if test.state == models.TestState.PENDING:
        test.state = models.TestState.RUNNING
    await db.flush()  # the Batch and its Perturbations get their IDs
    book = _book_spec(test)
    offer = Batch(
        id=batch.id,
        test_id=test.id,
        pair_start=batch.pair_start,
        pair_count=batch.pair_count,
        opening_seed=test.opening_seed,
        lane=lane,
        concurrency=batch.concurrency,
        dev_threads=test.dev_threads,
        base_threads=test.base_threads,
        dev_hash=test.dev_hash,
        base_hash=test.base_hash,
        dev_options=test.dev_options,
        base_options=test.base_options,
        syzygy=test.syzygy,
        resign=resign_rule(test.resign),
        draw=draw_rule(test.draw),
        tc=test.tc,
        dev=_build_spec(test.dev_engine, models.Side.DEV, test),
        base=_build_spec(test.base_engine, models.Side.BASE, test),
        lease_seconds=LEASE.total_seconds(),
        files=batch_files(test),
        book=book,
        save_pgns=test.save_pgns,
        perturbation=_next_perturbation(services, test, batch),
    )
    await db.commit()
    return BatchOffer(batch=offer)


def _next_perturbation(
    services: Services, test: models.Test, batch: models.Batch
) -> Perturbation | None:
    """The Perturbation the Batch's worker plays next, drawn if it wasn't yet, which the
    caller commits; None when the Batch has no more, or its test isn't SPSA."""
    if test.spsa is None:
        return None
    perturbation = tuning.next_to_play(test.spsa, batch, services.draws)
    if perturbation is None:
        return None
    return tuning.protocol_perturbation(test.spsa, perturbation)


def report_invalid(detail: str) -> Problem:
    return Problem(HTTPStatus.UNPROCESSABLE_CONTENT, ProblemType.REPORT_INVALID, detail)


def _finished_pairs(batch: models.Batch, report: Report) -> set[int]:
    """The report's finished pair numbers, once they fit the Batch and the counts."""
    finished = _pair_set(report.finished)
    if not finished <= set(_batch_pairs(batch)):
        raise report_invalid("The report finishes pairs outside the Batch.")
    if report.pairs != len(finished):
        raise report_invalid("The pentanomial counts a different number of pairs than finished.")
    if sum(report.endings.values()) > 2 * len(finished):
        raise report_invalid("The report has more game endings than games.")
    if not report.counts_agree():
        raise report_invalid("The game counts don't match the pentanomial.")
    return finished


def _endings(report: Report) -> dict[str, int]:
    return {str(ending): count for ending, count in report.endings.items() if count}


def _same_totals(batch: models.Batch, report: Report) -> bool:
    return (batch.results, batch.endings) == (report.results, _endings(report))


def _check_counts_follow(
    batch: models.Batch, known: set[int], finished: set[int], report: Report
) -> None:
    """Refuse a report whose counts don't follow from the Batch's.

    Every count in a cumulative report only grows as pairs finish: a pentanomial bucket,
    wins, losses, draws or an ending. A report of the same pairs counts them the same.
    """
    if known == finished and not _same_totals(batch, report):
        raise report_invalid("The report counts the same finished pairs differently.")
    if known < finished and _counts_shrink(batch, report):
        raise report_invalid("The report counts less of something than an earlier report did.")


def _counts_shrink(batch: models.Batch, report: Report) -> bool:
    """Whether the report counts fewer of something than the Batch already has."""
    endings = _endings(report)
    return not report.covers(batch.results) or any(
        endings.get(ending, 0) < count for ending, count in batch.endings.items()
    )


def sprt_verdict(llr: float, sprt: stats.Sprt) -> models.Verdict | None:
    """Passed once the LLR crosses the upper Wald bound, failed once it crosses the lower.

    Crossing is strict, as in OpenBench and Fishtest: an LLR on a bound decides nothing.
    """
    lower, upper = sprt.bounds
    if llr > upper:
        return models.Verdict.PASSED
    if llr < lower:
        return models.Verdict.FAILED
    return None


def results_point(test: models.Test, at: datetime) -> models.ResultsPoint:
    """A history point of the test's results now, with its statistics worked out."""
    pentanomial = test.results.pentanomial
    elo = stats.elo(pentanomial)
    nelo = stats.nelo(pentanomial)
    point = models.ResultsPoint(
        test_id=test.id,
        at=at,
        pentanomial=pentanomial,
        elo=elo.value,
        elo_error=elo.error,
        los=elo.los,
        nelo=nelo.value,
        nelo_error=nelo.error,
    )
    if (sprt := test.sprt) is not None:
        result = stats.sprt_elo(pentanomial, sprt)
        point.llr = result.llr
        point.sprt_elo = result.elo
        point.sprt_elo_low, point.sprt_elo_high = result.ci
        point.sprt_los = result.los
    return point


def _finish_if_done(test: models.Test, point: models.ResultsPoint, now: datetime) -> None:
    """Finish the test once its LLR crosses a bound or it reaches its last pair.

    `point` is the history point just added for the test's current totals. A crossing
    gives an SPRT its verdict, and the totals it was reached on stay its results from
    then on. A test with no maximum ends at the last pair number, verdict or not."""
    reported = test.reported_results
    sprt = test.sprt
    verdict = None
    if sprt is not None and point.llr is not None:
        verdict = sprt_verdict(point.llr, sprt)
    last = _LAST_PAIR if test.pairs is None else test.pairs
    if verdict is None and reported.pairs < last:
        return
    if verdict is not None:
        test.verdict = verdict
        test.verdict_results = reported
        test.verdict_endings = test.endings
    test.state = models.TestState.FINISHED
    test.finished_at = now


def _record_end(
    db: AsyncSession, test: models.Test, point: models.ResultsPoint, now: datetime
) -> None:
    """Note in the test's History that it ended by itself: by its verdict, or at its last
    pair."""
    details: dict[str, JsonValue] = {"pairs": test.results.pairs}
    action = models.AuditAction.TEST_FINISHED
    if test.verdict is not None:
        action = models.AuditAction.TEST_VERDICT
        details |= {"verdict": test.verdict, "llr": point.llr}
    audit.record_test_event(db, now, action, test, details)


def no_such_batch() -> Problem:
    return Problem(
        HTTPStatus.NOT_FOUND, ProblemType.BATCH_NOT_FOUND, "This worker has no such Batch."
    )


async def workers_batch(
    db: AsyncSession, services: Services, worker: models.Worker, batch_id: int
) -> tuple[models.Batch, models.Test, datetime]:
    """The worker's Batch and its test, both locked, and now, whether or not its lease
    is live. The worker is read again once they are locked, so a disable that committed
    while this waited is seen.

    The test is locked first: whoever holds its lock may end any of its Batches, so a
    worker's Lanes reporting at once never wait for each other's Batch in a circle."""
    test_id = await db.scalar(
        select(models.Batch.test_id).where(
            models.Batch.id == batch_id, models.Batch.worker_id == worker.id
        )
    )
    if test_id is None:
        raise no_such_batch()
    # Offers hold the test's lock while they decide which leases ran out, so read the
    # clock only once holding it: a lease an offer already reissued stays expired.
    test = await db.get(models.Test, test_id, with_for_update=True, populate_existing=True)
    batch = await db.get(models.Batch, batch_id, with_for_update=True, populate_existing=True)
    if test is None or batch is None:  # deleted, perhaps while this waited
        raise no_such_batch()
    await db.refresh(worker)
    now = services.clock.now()
    mark_seen(worker, now)
    return batch, test, now


async def _leased_batch(
    db: AsyncSession, services: Services, worker: models.Worker, batch_id: int
) -> tuple[models.Batch, models.Test, datetime]:
    """The worker's Batch and its test, both locked, while its lease is live, and now;
    once the lease has run out, commit the call's stamp on the worker and refuse.

    The stamp tells a restart the instance was up after the lease ran out, so
    `extend_leases_after_downtime` leaves it expired."""
    batch, test, now = await workers_batch(db, services, worker, batch_id)
    if now >= batch.lease_expires_at:
        await db.commit()  # the Problem rolls back what is left uncommitted
        raise Problem(
            HTTPStatus.GONE,
            ProblemType.LEASE_EXPIRED,
            "The Batch's lease ran out; its unfinished pairs went back to the test.",
        )
    return batch, test, now


def _playing(test: models.Test) -> None:
    """Mark the test running: a worker plays a Batch of it. A pending test with a live
    Batch was paused and resumed before the worker heard of the pause."""
    if test.state == models.TestState.PENDING:
        test.state = models.TestState.RUNNING


def _record_compilers(batch: models.Batch, compiled: Compiled) -> None:
    """Keep the compilers the worker built, or tried to build, each side with."""
    if compiled.dev_compiler is not None:
        batch.dev_compiler = str(compiled.dev_compiler)
    if compiled.base_compiler is not None:
        batch.base_compiler = str(compiled.base_compiler)


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def nps_factor(test: models.Test, report: BenchReport) -> float:
    """The test's Reference NPS over the worker's mean bench speed, by its scale method."""
    dev = test.reference_nps / _mean(report.dev.nps)
    base = test.reference_nps / _mean(report.base.nps)
    match test.scale_method:
        case models.ScaleMethod.DEV:
            return dev
        case models.ScaleMethod.BASE:
            return base
        case models.ScaleMethod.MEAN:
            return (dev + base) / 2


def _bench_mismatch(
    expected: int | None, side: models.Side, result: BenchResult
) -> models.TestBlock | None:
    """A Block if the slots disagree, or any differs from the side's expected bench."""
    if len(set(result.nodes)) == 1 and expected in {None, result.nodes[0]}:
        return None
    return models.TestBlock(
        reason=models.BlockReason.BENCH_MISMATCH,
        side=side,
        expected=expected,
        reported=list(result.nodes),
    )


async def _block(  # noqa: PLR0913  # the services, then what the Block is of
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch: models.Batch,
    block: models.TestBlock,
    *,
    now: datetime,
) -> None:
    """Block the Batch's worker from its test, noting it in the test's History, and end
    its leases on the test that haven't ended already, so their pairs go back. A worker
    already Blocked, by another of its Lanes, stays Blocked for that one's reason."""
    # Already locked and loaded by the caller, so this reads no row.
    test = await db.get_one(models.Test, batch.test_id)
    if any(known.worker_id == worker.id for known in test.blocks):
        await _end_leases(db, test, worker, now, models.BatchEnd.BLOCKED)
        return
    block.test_id, block.worker_id, block.created_at = batch.test_id, batch.worker_id, now
    await db.merge(block)
    audit.record_test_event(
        db,
        now,
        models.AuditAction.TEST_WORKER_BLOCKED,
        test,
        {"worker_id": str(worker.id), "worker": worker.name, "reason": block.reason},
    )
    # The merge left the test's loaded Blocks as they were: reload them, so the event's
    # snapshot shows this one, as in "Build failing".
    await db.flush()
    await db.refresh(test, ["blocks"])
    await services.webhooks.emit(
        db,
        models.WebhookEventType.TEST_PROBLEM,
        work=test,
        worker=worker,
        details={"reason": block.reason},
    )
    await _end_leases(db, test, worker, now, models.BatchEnd.BLOCKED)


def _mark_ended(batch: models.Batch, now: datetime, why: models.BatchEnd) -> None:
    """Note why the instance ended the Batch, unless it ended already."""
    if batch.ended is None and now < batch.lease_expires_at:
        batch.ended = why


def _end(batch: models.Batch, now: datetime, why: models.BatchEnd) -> None:
    """End the Batch's lease now, if it hasn't ended already, noting why, so its
    unfinished pairs go back to the test."""
    _mark_ended(batch, now, why)
    batch.lease_expires_at = min(batch.lease_expires_at, now)


async def _end_lease(
    db: AsyncSession, batch: models.Batch, now: datetime, why: models.BatchEnd
) -> None:
    """End the Batch's lease and commit."""
    _end(batch, now, why)
    await db.commit()


async def _end_leases(
    db: AsyncSession,
    test: models.Test,
    worker: models.Worker,
    now: datetime,
    why: models.BatchEnd,
) -> None:
    """End every live lease the worker has on the test, one per Lane, as `_end_lease`
    does. The caller holds the test's lock."""
    live = await db.scalars(
        select(models.Batch).where(
            models.Batch.test_id == test.id,
            models.Batch.worker_id == worker.id,
            models.Batch.lease_expires_at > now,
        )
    )
    for batch in live:
        _end(batch, now, why)
    await db.commit()


async def _stop_batch(
    db: AsyncSession, test: models.Test, worker: models.Worker, batch: models.Batch, now: datetime
) -> None:
    """End the lease of a Batch whose test is no longer open: with every other the worker
    has there if it is paused, but if it is closed the others still get their last
    report in."""
    if test.state == models.TestState.PAUSED:
        await _end_leases(db, test, worker, now, models.BatchEnd.STOPPED)
    else:
        await _end_lease(db, batch, now, models.BatchEnd.STOPPED)


async def record_bench(
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    report: BenchReport | BenchFailure,
) -> BenchReply:
    """Scale the Batch's time control to the worker's speed, or Block the worker.

    A failed bench, one that doesn't match a side's expected bench, or a speed too slow
    for the instance's NPS factor limit Blocks the worker from this test only. Its
    leases on the test then end at once, one per Lane, so their pairs go back to the test
    for other workers. A disabled worker is told to stop, and its leases on the test end too.
    """
    batch, test, now = await _leased_batch(db, services, worker, batch_id)
    # Whatever the bench says, the worker built both engines to run it.
    batch.built = test.built = True
    if test.state not in models.OPEN_STATES:
        # Paused or ended while the worker built or benched: nothing to play, nothing to
        # Block.
        await _stop_batch(db, test, worker, batch, now)
        return StopBatch()
    _record_compilers(batch, report)
    if (disabled := await disabled_notice(db, worker)) is not None:
        await _end_leases(db, test, worker, now, models.BatchEnd.STOPPED)
        return StopBatch(disabled=disabled)
    if isinstance(report, BenchFailure):
        failed = models.TestBlock(
            reason=models.BlockReason.BENCH_FAILED,
            side=models.Side(report.failed),
            detail=report.error,
        )
        await _block(db, services, worker, batch, failed, now=now)
        return StopBatch()
    if not len(report.dev.nodes) == len(report.base.nodes) == batch.concurrency:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            ProblemType.BENCH_INVALID,
            f"Bench each engine on all {batch.concurrency} of the Batch's game slots at once.",
        )
    speeds = [(dev + base) / 2 for dev, base in zip(report.dev.nps, report.base.nps, strict=True)]
    worker.slot_nps = _slot_speeds(worker, test, batch, speeds)
    settings = await db.get_one(models.InstanceSettings, 1)
    factor = nps_factor(test, report)
    batch.nps_factor = factor
    block = _bench_mismatch(test.dev_bench, models.Side.DEV, report.dev) or _bench_mismatch(
        test.base_bench, models.Side.BASE, report.base
    )
    if block is None:
        # A side with no expected bench yet takes this worker's, now it is known to be
        # consistent: the first reported bench becomes the expected one.
        test.dev_bench = report.dev.nodes[0]
        test.base_bench = report.base.nodes[0]
    if block is None and plays_on_time(test.tc) and factor > settings.max_nps_factor:
        block = models.TestBlock(reason=models.BlockReason.TOO_SLOW, nps_factor=factor)
    if block is not None:
        await _block(db, services, worker, batch, block, now=now)
        return StopBatch(nps_factor=factor)
    batch.lease_expires_at = now + LEASE
    _playing(test)
    await db.commit()
    return PlayBatch(
        tc=scaled_time_control(test.tc, factor),
        nps_factor=factor,
        lease_seconds=LEASE.total_seconds(),
    )


async def record_failure(
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    failure: BuildFailure | FileFailure,
) -> StopBatch:
    """Block the worker from the Batch's test because an engine failed to build, keeping
    the end of the build log, or because it couldn't fetch or verify a file the test
    plays with. Its pairs go back to the test for other workers.

    A build or a download may outlast the Batch's lease, so this needs no live lease:
    the worker is Blocked all the same, and never tries the same build or file for the
    test again."""
    batch, test, now = await workers_batch(db, services, worker, batch_id)
    if test.state in models.CLOSED_STATES:
        # Ended while the worker built: nothing to play, nothing to Block. A paused test
        # still Blocks it, so it isn't handed the same build once the test resumes.
        await _end_lease(db, batch, now, models.BatchEnd.STOPPED)
        return StopBatch()
    if isinstance(failure, FileFailure):
        if failure.file not in batch_files(test):
            raise report_invalid("The failed file is not one of the Batch's files.")
        block = models.TestBlock(
            reason=models.BlockReason.FILE_FAILED, file=failure.file, detail=failure.error
        )
    else:
        _record_compilers(batch, failure)
        block = models.TestBlock(
            reason=models.BlockReason.BUILD_FAILED,
            side=models.Side(failure.failed),
            detail=failure.error,
            log=failure.log,
        )
    await _block(db, services, worker, batch, block, now=now)
    return StopBatch()


async def _time_loss_block(
    db: AsyncSession, test: models.Test, worker_id: uuid.UUID
) -> models.TestBlock | None:
    """A Block if the worker's time forfeits on the test pass MAX_TIME_FORFEIT_SHARE of
    its games there, since it last restarted or was retried, once those games reach
    MIN_TIME_FORFEIT_GAMES. A test that doesn't play on time never gives one."""
    if not plays_on_time(test.tc):
        return None
    batch = models.Batch
    row = await db.execute(
        select(
            func.sum(batch.wins + batch.losses + batch.draws),
            func.sum(batch.endings[Termination.TIME_FORFEIT.value].as_integer()),
        ).where(
            batch.test_id == test.id, batch.worker_id == worker_id, ~batch.time_loss_count_reset
        )
    )
    games, forfeits = (total or 0 for total in row.one())
    if games < MIN_TIME_FORFEIT_GAMES or forfeits <= games * MAX_TIME_FORFEIT_SHARE:
        return None
    return models.TestBlock(
        reason=models.BlockReason.TIME_LOSSES, time_forfeits=forfeits, games=games
    )


async def _announce_start(
    db: AsyncSession, services: Services, test: models.Test, pairs_before: int
) -> None:
    """Tell webhooks the test started, if its first pairs were just reported."""
    if pairs_before == 0 and test.reported_results.pairs > 0:
        await services.webhooks.emit(db, models.WebhookEventType.TEST_STARTED, work=test)


async def record_report(
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    report: Report,
) -> ReportReply:
    """Replace the Batch's totals with the cumulative report and finish the test when done.

    A report that finishes no pair the Batch didn't already have finished (a replay,
    or an older report arriving late) leaves the totals alone. One that finishes more
    pairs must count at least as much of everything as the Batch has. A finished or cancelled
    test still stores its Batches' reports, and the worker is told to stop. They count
    in its results unless an SPRT verdict froze them. A paused test also tells the
    worker to stop, and ends its Lanes' leases so their unfinished pairs go back to the
    test for when it resumes. A worker whose time forfeits now pass
    MAX_TIME_FORFEIT_SHARE of at least MIN_TIME_FORFEIT_GAMES games on the test is told
    to stop too: its results count, but it is Blocked from the test and its Lanes'
    unfinished pairs go back to it at once. A disabled worker is told to stop as for a
    pause: the report counts, and its leases on the test end.

    In an SPSA test, each Perturbation the report finishes for the first time is applied
    once, in the same transaction that stores the report, and only whole Perturbations
    count: the report's finished pairs and totals must be exactly theirs. Unless the
    worker is told to stop, the reply carries the Batch's next Perturbation, drawn once
    this report is applied, or as an earlier report already drew it.
    """
    batch, test, now = await _leased_batch(db, services, worker, batch_id)
    finished = _finished_pairs(batch, report)
    try:
        perturbations = tuning.finished_perturbations(test.spsa, batch, report, finished)
    except tuning.ResultsError as error:
        raise report_invalid(str(error)) from error
    if finished and batch.nps_factor is None:
        raise Problem(
            HTTPStatus.CONFLICT,
            ProblemType.BENCH_REQUIRED,
            "Bench the Batch before reporting finished pairs.",
        )
    pairs_before = test.reported_results.pairs
    known = _pair_set(batch.finished)
    _check_counts_follow(batch, known, finished, report)
    if known <= finished:
        batch.finished = format_pair_ranges(finished)
        test.count_report(batch, report.results, _endings(report))
        batch.reported_at = now
        tuning.apply(db, test, perturbations, now)
    elif not finished < known:  # neither older nor newer: the reports disagree
        raise report_invalid("The report drops pairs that an earlier report finished.")
    batch.lease_expires_at = now + LEASE
    _playing(test)
    await _announce_start(db, services, test, pairs_before)
    # A frozen verdict leaves later pairs out; a manual finish or cancel doesn't.
    if test.verdict is None and test.results.pairs > pairs_before:
        point = results_point(test, now)
        test.latest_point = point
        if test.state not in models.CLOSED_STATES:
            _finish_if_done(test, point, now)
            if test.state == models.TestState.FINISHED:
                _record_end(db, test, point, now)
                await services.webhooks.emit(db, models.WebhookEventType.TEST_FINISHED, work=test)
    disabled = await disabled_notice(db, worker)
    stop = test.state not in models.OPEN_STATES or disabled is not None
    perturbation = None
    # Blocked even once the test has finished, so the workers table shows the machine.
    if (block := await _time_loss_block(db, test, worker.id)) is not None:
        await _block(db, services, worker, batch, block, now=now)
        stop = True
    elif test.state == models.TestState.PAUSED or disabled is not None:
        # The unfinished pairs go back at once: for when the test resumes, or to other
        # workers.
        await _end_leases(db, test, worker, now, models.BatchEnd.STOPPED)
    else:
        if stop:
            # Closed: the worker stops, though its lease runs on for its last report.
            _mark_ended(batch, now, models.BatchEnd.STOPPED)
        else:
            perturbation = _next_perturbation(services, test, batch)
        await db.commit()
    return ReportReply(
        action="stop" if stop else "continue",
        lease_seconds=LEASE.total_seconds(),
        disabled=disabled,
        perturbation=perturbation,
    )
