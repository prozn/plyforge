"""The Workers table and worker page as the API shows them: rows, totals and the
worker page, built from the workers, their Batches and Blocks."""

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from http import HTTPStatus

from sqlalchemy import Row, Select, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, lazyload

from plyforge import models, pace
from plyforge.api.contribution import contribution_by, cpu_hours, games_per_day
from plyforge.api.paging import paged_tuples
from plyforge.api.redaction import short_commit_ref
from plyforge.api.schemas import (
    Block,
    Contribution,
    LiveBatch,
    SlotSpeed,
    SlotSpeeds,
    WorkerBatch,
    WorkerBatchProgress,
    WorkerBatchStatus,
    WorkerBlock,
    WorkerCoreClass,
    WorkerDetail,
    WorkerDisabled,
    WorkerFilters,
    WorkerPage,
    WorkerProblem,
    WorkerRow,
    WorkerSection,
    WorkerState,
    WorkerTest,
    WorkerTotals,
    WorkerUpdated,
)
from plyforge.permissions import disable_level, may_enable, may_retry_block, may_retry_worker
from plyforge.problems import Problem
from plyforge.services import Services
from plyforge.workers import SERVER_VERSION, SlotBench, inactive_since, slot_bench
from plyforge_protocol import PROTOCOL_VERSION, Capabilities

# The worker page lists this many of the newest Batches no longer played.
RECENT_BATCHES = 10
# The worker page charts the games of this many days, as the user page does.
CONTRIBUTION_DAYS = 30


@dataclass(frozen=True)
class _Listed:
    """A worker with the member and worker token it connects with, and the member who
    disabled it, if it is disabled."""

    worker: models.Worker
    owner: str
    token: models.WorkerToken
    disabled_by: str | None


def with_disabler[*Ts](query: Select[*Ts]) -> Select[*Ts, str | None]:
    """`query` of workers with the username of whoever disabled each, or None."""
    disabler = aliased(models.User)
    return query.add_columns(disabler.username).outerjoin(
        disabler, disabler.id == models.Worker.disabled_by_id
    )


def _listed() -> Select[models.Worker, str, models.WorkerToken, str | None]:
    return with_disabler(
        select(models.Worker, models.User.username, models.WorkerToken)
        .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
        .join(models.User, models.User.id == models.WorkerToken.user_id)
    )


def disabled_view(worker: models.Worker, by: str | None) -> WorkerDisabled | None:
    """Why the worker is disabled, given who disabled it; None while it is enabled."""
    if (
        worker.disabled_at is None
        or worker.disabled_reason is None
        or worker.disabled_level is None
        or by is None
    ):
        return None
    return WorkerDisabled(
        reason=worker.disabled_reason, by=by, level=worker.disabled_level, since=worker.disabled_at
    )


@dataclass(frozen=True)
class _Activity:
    """What the rows of some workers need beyond the workers themselves."""

    # Each playing worker's Batches, oldest first: one on each of its Lanes, all of one
    # test, which `tests` has.
    playing: dict[uuid.UUID, list[models.Batch]]
    # The CPU threads each playing worker's games take, on all its Lanes.
    threads_busy: dict[uuid.UUID, int]
    tests: dict[int, WorkerTest]
    blocks: dict[uuid.UUID, int]
    games_7d: dict[uuid.UUID, int]
    nps_factors: dict[uuid.UUID, float]
    max_nps_factor: float


async def _worker_tests(
    db: AsyncSession, test_ids: set[int], *, public: bool
) -> dict[int, WorkerTest]:
    """The tests by ID as worker pages name them, redacted here for the Public view:
    only here are the pinned commits and whether each side's Engine is private to hand."""
    dev_engine = aliased(models.Engine)
    base_engine = aliased(models.Engine)
    rows = await db.execute(
        select(
            models.Test.id,
            models.Test.type,
            models.Test.state,
            models.Test.verdict,
            models.Test.title,
            dev_engine.slug,
            models.Test.dev_ref,
            models.Test.dev_sha,
            dev_engine.credential_set_at.is_not(None),
            models.Test.base_ref,
            models.Test.base_sha,
            base_engine.credential_set_at.is_not(None),
            func.jsonb_array_length(models.SpsaState.parameters),
        )
        .join(dev_engine, dev_engine.id == models.Test.dev_engine_id)
        .join(base_engine, base_engine.id == models.Test.base_engine_id)
        .outerjoin(models.SpsaState, models.SpsaState.test_id == models.Test.id)
        .where(models.Test.id.in_(test_ids))
    )

    def ref(ref: str, sha: str, private: bool) -> str:
        return short_commit_ref(ref, sha) if public and private else ref

    return {
        test_id: WorkerTest(
            id=test_id,
            type=type_,
            state=state,
            verdict=verdict,
            title=title,
            engine=slug,
            dev_ref=ref(dev_ref, dev_sha, dev_private),
            base_ref=ref(base_ref, base_sha, base_private),
            spsa_parameters=parameters,
        )
        for (
            test_id,
            type_,
            state,
            verdict,
            title,
            slug,
            dev_ref,
            dev_sha,
            dev_private,
            base_ref,
            base_sha,
            base_private,
            parameters,
        ) in rows
    }


async def _activity(
    db: AsyncSession, ids: list[uuid.UUID], now: datetime, *, public: bool
) -> _Activity:
    batches = await pace.batches_playing(db, now, worker_ids=ids)
    test_ids = {batch.test_id for batch in batches}
    rows = await db.execute(
        select(models.Test.id, models.Test.dev_threads, models.Test.base_threads).where(
            models.Test.id.in_(test_ids)
        )
    )
    threads = {test_id: max(dev, base) for test_id, dev, base in rows}
    tests = await _worker_tests(db, test_ids, public=public)
    # Unless the instance told it to stop or its test has closed since.
    playing: dict[uuid.UUID, list[models.Batch]] = {}
    threads_busy: Counter[uuid.UUID] = Counter()
    for batch in batches:
        test, game_threads = tests.get(batch.test_id), threads.get(batch.test_id)
        if test is None or game_threads is None:
            continue  # deleted since its Batches were read
        if batch.ended is None and test.state not in models.CLOSED_STATES:
            playing.setdefault(batch.worker_id, []).append(batch)
            threads_busy[batch.worker_id] += batch.concurrency * game_threads
    blocks = await db.execute(
        select(models.TestBlock.worker_id, func.count())
        .where(models.TestBlock.worker_id.in_(ids))
        .group_by(models.TestBlock.worker_id)
    )
    games = await db.execute(
        select(
            models.Batch.worker_id,
            func.sum(models.Batch.wins + models.Batch.losses + models.Batch.draws),
        )
        .where(models.Batch.worker_id.in_(ids), models.Batch.reported_at > now - timedelta(days=7))
        .group_by(models.Batch.worker_id)
    )
    factors = await db.execute(
        select(models.Batch.worker_id, models.Batch.nps_factor)
        .ext(distinct_on(models.Batch.worker_id))
        .where(models.Batch.worker_id.in_(ids), models.Batch.nps_factor.is_not(None))
        .order_by(models.Batch.worker_id, models.Batch.id.desc())
    )
    settings = await db.get_one(models.InstanceSettings, 1)
    return _Activity(
        playing=playing,
        threads_busy=threads_busy,
        tests=tests,
        blocks={worker_id: int(count) for worker_id, count in blocks},
        games_7d={worker_id: int(total or 0) for worker_id, total in games},
        nps_factors={worker_id: factor for worker_id, factor in factors if factor is not None},
        max_nps_factor=settings.max_nps_factor,
    )


def _version_problem(worker: models.Worker) -> WorkerProblem | None:
    """Out of date or Needs upgrade, if the worker's version isn't the instance's."""
    if worker.protocol_version != PROTOCOL_VERSION:
        return WorkerProblem.NEEDS_UPGRADE
    if worker.version != SERVER_VERSION:
        return WorkerProblem.OUT_OF_DATE
    return None


def _problems(
    capabilities: Capabilities,
    speeds: SlotBench | None,
    blocks: int,
    factor: float | None,
    max_factor: float,
) -> list[WorkerProblem]:
    problems: list[WorkerProblem] = []
    if blocks:
        problems.append(WorkerProblem.BLOCKED)
    layout = capabilities.topology
    if layout is not None and sum(1 for c in layout.classes if c.in_use) > 1:
        problems.append(WorkerProblem.MIXED_CORE_CLASSES)
    if layout is None or not layout.known or capabilities.cpu_list is None:
        problems.append(WorkerProblem.TOPOLOGY_UNKNOWN)
    if speeds is not None and speeds.uneven:
        problems.append(WorkerProblem.UNEVEN_SPEED)
    if factor is not None and factor > max_factor:
        problems.append(WorkerProblem.TOO_SLOW)
    return problems


def _row(listed: _Listed, activity: _Activity, active: bool) -> WorkerRow:
    worker = listed.worker
    capabilities = Capabilities.model_validate(worker.capabilities)
    playing = activity.playing.get(worker.id, [])
    state = WorkerState.OFFLINE
    if active:
        state = WorkerState.PLAYING if playing else WorkerState.IDLE
    blocks = activity.blocks.get(worker.id, 0)
    layout = capabilities.topology
    speeds = slot_bench(worker)
    version_problem = _version_problem(worker)
    return WorkerRow(
        id=worker.id,
        name=worker.name,
        owner=listed.owner,
        token_label=listed.token.label,
        token_revoked=listed.token.revoked_at is not None,
        state=state,
        current_test=activity.tests[playing[0].test_id] if playing else None,
        live_batch_count=len(playing),
        cpu=capabilities.cpu,
        os=capabilities.os,
        arch=capabilities.arch,
        threads=capabilities.threads,
        core_classes=[]
        if layout is None
        else [
            WorkerCoreClass(
                name=c.name, cores=c.cores, cpus=c.cpus, in_use=c.in_use, cpu_list=c.cpu_list
            )
            for c in layout.classes
        ],
        bench_nps=None if speeds is None else speeds.mean,
        version=worker.version,
        out_of_date=worker.version != SERVER_VERSION,
        games_7d=activity.games_7d.get(worker.id, 0),
        last_seen_at=worker.last_seen_at,
        block_count=blocks,
        problems=([] if version_problem is None else [version_problem])
        + _problems(
            capabilities,
            speeds,
            blocks,
            activity.nps_factors.get(worker.id),
            activity.max_nps_factor,
        ),
        disabled=disabled_view(worker, listed.disabled_by),
    )


async def _rows(
    db: AsyncSession, listed: list[_Listed], now: datetime, *, active: bool, public: bool
) -> list[WorkerRow]:
    activity = await _activity(db, [entry.worker.id for entry in listed], now, public=public)
    rows = [_row(entry, activity, active) for entry in listed]
    return [worker.public_view() for worker in rows] if public else rows


def _active_order(worker: WorkerRow) -> tuple[bool, str, str]:
    """How active workers sort: Playing first, then by name."""
    return (worker.state != WorkerState.PLAYING, worker.name.lower(), str(worker.id))


async def totals(db: AsyncSession, now: datetime) -> WorkerTotals:
    """The fleet at a glance."""
    rows = await db.execute(
        _listed().where(models.Worker.last_seen_at > await inactive_since(db, now))
    )
    connected = [worker for worker, *_ in rows]
    # Only counted, so nothing of the tests is shown.
    activity = await _activity(db, [worker.id for worker in connected], now, public=True)
    problem_counts = Counter(_version_problem(worker) for worker in connected)
    return WorkerTotals(
        connected=len(connected),
        playing=len(activity.playing),
        threads_busy=sum(activity.threads_busy.values()),
        blocked=sum(1 for worker in connected if activity.blocks.get(worker.id)),
        out_of_date=problem_counts[WorkerProblem.OUT_OF_DATE],
        needs_upgrade=problem_counts[WorkerProblem.NEEDS_UPGRADE],
        server_version=SERVER_VERSION,
    )


async def section_page(
    db: AsyncSession, user: models.User | None, filters: WorkerFilters, now: datetime
) -> WorkerPage:
    """One page of a section of the Workers table."""
    query = _listed()
    if filters.mine and user is not None:
        query = query.where(models.WorkerToken.user_id == user.id)
    if filters.section == WorkerSection.DISABLED:
        return await _disabled_page(db, query, filters, now, public=user is None)
    since = await inactive_since(db, now)
    query = query.where(models.Worker.disabled_at.is_(None))
    if filters.section == WorkerSection.ACTIVE:
        # Few enough to sort whole: whether each is playing comes from its Batches.
        rows = await db.execute(query.where(models.Worker.last_seen_at > since))
        listed = [_Listed(*row) for row in rows]
        active = await _rows(db, listed, now, active=True, public=user is None)
        active.sort(key=_active_order)
        page = active[filters.offset : filters.offset + filters.limit]
        return WorkerPage(items=page, total=len(active), limit=filters.limit, offset=filters.offset)
    query = query.where(models.Worker.last_seen_at <= since)

    async def _to_items(
        rows: Sequence[Row[models.Worker, str, models.WorkerToken, str | None]],
    ) -> list[WorkerRow]:
        return await _rows(
            db, [_Listed(*row) for row in rows], now, active=False, public=user is None
        )

    return await paged_tuples(
        db,
        query.order_by(models.Worker.last_seen_at.desc(), models.Worker.id),
        filters,
        WorkerPage,
        _to_items,
    )


async def _disabled_page(
    db: AsyncSession,
    query: Select[models.Worker, str, models.WorkerToken, str | None],
    filters: WorkerFilters,
    now: datetime,
    *,
    public: bool,
) -> WorkerPage:
    """One page of the Disabled section: every disabled worker, seen lately or not, by
    name."""

    async def _to_items(
        rows: Sequence[Row[models.Worker, str, models.WorkerToken, str | None]],
    ) -> list[WorkerRow]:
        listed = [_Listed(*row) for row in rows]
        activity = await _activity(db, [entry.worker.id for entry in listed], now, public=public)
        since = await inactive_since(db, now)
        disabled = [_row(e, activity, active=e.worker.last_seen_at > since) for e in listed]
        return [worker.public_view() for worker in disabled] if public else disabled

    return await paged_tuples(
        db,
        query.where(models.Worker.disabled_at.is_not(None)).order_by(
            func.lower(models.User.username if public else models.Worker.name), models.Worker.id
        ),
        filters,
        WorkerPage,
        _to_items,
    )


async def member_workers(
    db: AsyncSession, user_id: int, now: datetime, *, public: bool = False
) -> list[WorkerRow]:
    """Every worker connecting with a member's worker tokens: active ones first, as the
    Workers table sorts them, then the others, most recently seen first."""
    since = await inactive_since(db, now)
    rows = await db.execute(
        _listed()
        .where(models.WorkerToken.user_id == user_id)
        .order_by(models.Worker.last_seen_at.desc(), models.Worker.id)
    )
    listed = [_Listed(*row) for row in rows]
    active = await _rows(
        db, [e for e in listed if e.worker.last_seen_at > since], now, active=True, public=public
    )
    active.sort(key=_active_order)
    offline = await _rows(
        db, [e for e in listed if e.worker.last_seen_at <= since], now, active=False, public=public
    )
    return active + offline


def worker_not_found(worker_id: uuid.UUID) -> Problem:
    return Problem(HTTPStatus.NOT_FOUND, "worker-not-found", f"There is no worker {worker_id}.")


def block_of(block: models.TestBlock) -> Block:
    return Block(
        reason=block.reason,
        side=block.side,
        expected=block.expected,
        reported=block.reported,
        nps_factor=block.nps_factor,
        detail=block.detail,
        time_forfeits=block.time_forfeits,
        games=block.games,
        file=block.file,
        since=block.created_at,
    )


def publish_worker(services: Services, worker_id: uuid.UUID) -> None:
    """Tell the instance's event stream the worker changed. Call it once the change is
    committed."""
    event = WorkerUpdated(worker_id=worker_id)
    services.events.publish(None, event, public_event=event)


async def _contribution(db: AsyncSession, worker_id: uuid.UUID, now: datetime) -> Contribution:
    totals = (
        await db.execute(
            contribution_by(models.Worker.id, now).where(models.Worker.id == worker_id)
        )
    ).first()
    _, total, games_7d, games_30d, cpu_seconds = totals or (worker_id, 0, 0, 0, 0)
    return Contribution(
        games=int(total),
        games_7d=int(games_7d or 0),
        games_30d=int(games_30d or 0),
        cpu_hours=cpu_hours(cpu_seconds),
        games_per_day=await games_per_day(
            db, now, CONTRIBUTION_DAYS, models.Batch.worker_id == worker_id
        ),
    )


_ENDED = {
    models.BatchEnd.BLOCKED: WorkerBatchStatus.BLOCKED,
    models.BatchEnd.STOPPED: WorkerBatchStatus.STOPPED,
}


def _batch_status(batch: models.Batch, test: WorkerTest, now: datetime) -> WorkerBatchStatus | None:
    """What became of the Batch; None while it is live."""
    if pace.finished_pairs(batch) >= batch.pair_count:
        return WorkerBatchStatus.FINISHED
    if batch.ended is not None:
        return _ENDED[batch.ended]
    if now >= batch.lease_expires_at:
        return WorkerBatchStatus.EXPIRED
    if batch.superseded:
        return WorkerBatchStatus.SUPERSEDED
    if test.state in models.CLOSED_STATES:
        # The lease runs on only for the worker's last report.
        return WorkerBatchStatus.STOPPED
    return None


def _batch_progress(batch: models.Batch, test: WorkerTest) -> WorkerBatchProgress:
    return WorkerBatchProgress(
        id=batch.id,
        test=test,
        pairs=batch.pair_count,
        finished_pairs=pace.finished_pairs(batch),
        wins=batch.wins,
        losses=batch.losses,
        draws=batch.draws,
        created_at=batch.created_at,
        reported_at=batch.reported_at,
    )


def _live_batches(batches: list[models.Batch], tests: dict[int, WorkerTest]) -> list[LiveBatch]:
    """The Batches in the order of their Lanes' CPUs, so each Lane keeps its place as its
    Batches come and go; oldest first where the worker can't pin."""
    return [
        LiveBatch(
            **_batch_progress(batch, tests[batch.test_id]).model_dump(),
            slots=batch.concurrency,
            threads=batch.lane_threads,
            cpu_list=batch.lane_cpus,
            lease_expires_at=batch.lease_expires_at,
        )
        for batch in sorted(batches, key=lambda b: (b.lane_cpus or [], b.id))
    ]


async def _recent_batches(
    db: AsyncSession,
    worker_id: uuid.UUID,
    playing: list[models.Batch],
    now: datetime,
    *,
    public: bool,
) -> list[WorkerBatch]:
    """The worker's newest Batches other than those `playing`, which were read before:
    leaves out a Batch that went live since, and one whose test was deleted since."""
    batches = list(
        await db.scalars(
            select(models.Batch)
            .where(
                models.Batch.worker_id == worker_id,
                models.Batch.id.not_in([batch.id for batch in playing]),
            )
            .order_by(models.Batch.id.desc())
            .limit(RECENT_BATCHES)
        )
    )
    tests = await _worker_tests(db, {batch.test_id for batch in batches}, public=public)
    return [
        WorkerBatch(
            **_batch_progress(batch, test).model_dump(),
            status=status,
        )
        for batch in batches
        if (test := tests.get(batch.test_id)) is not None
        and (status := _batch_status(batch, test, now)) is not None
    ]


async def blocked_tests(
    db: AsyncSession, worker_id: uuid.UUID
) -> list[tuple[models.TestBlock, models.Test]]:
    """The worker's Blocks, newest first, each with its test, whose Batches and Blocks
    are left unloaded."""
    rows = await db.execute(
        select(models.TestBlock, models.Test)
        .join(models.Test, models.Test.id == models.TestBlock.test_id)
        .where(models.TestBlock.worker_id == worker_id)
        .options(lazyload(models.Test.batches), lazyload(models.Test.blocks))
        .order_by(models.TestBlock.created_at.desc(), models.TestBlock.test_id)
    )
    return [(block, test) for block, test in rows]


async def _find_listed(db: AsyncSession, worker_id: uuid.UUID) -> _Listed | None:
    found = (await db.execute(_listed().where(models.Worker.id == worker_id))).one_or_none()
    return None if found is None else _Listed(*found)


async def public_worker_row(
    db: AsyncSession, worker_id: uuid.UUID, now: datetime
) -> WorkerRow | None:
    """The worker's row of the Workers table, if it exists."""
    listed = await _find_listed(db, worker_id)
    if listed is None:
        return None
    active = listed.worker.last_seen_at > await inactive_since(db, now)
    [row] = await _rows(db, [listed], now, active=active, public=True)
    return row


async def detail(
    db: AsyncSession, user: models.User | None, worker_id: uuid.UUID, now: datetime
) -> WorkerDetail:
    """The worker page, as `user` sees it."""
    listed = await _find_listed(db, worker_id)
    if listed is None:
        raise worker_not_found(worker_id)
    worker, token = listed.worker, listed.token
    public = user is None
    activity = await _activity(db, [worker.id], now, public=public)
    active = worker.last_seen_at > await inactive_since(db, now)
    row = _row(listed, activity, active)
    playing = activity.playing.get(worker.id, [])
    capabilities = Capabilities.model_validate(worker.capabilities)
    blocked = await blocked_tests(db, worker.id)
    tests = await _worker_tests(db, {test.id for _, test in blocked}, public=public)
    may_retry_all = user is not None and may_retry_worker(user, token.user_id)
    layout = capabilities.topology
    speeds = slot_bench(worker)
    page = WorkerDetail(
        **row.model_dump(),
        created_at=worker.created_at,
        cpus=capabilities.cpus,
        ram_mb=capabilities.ram_mb,
        syzygy=capabilities.syzygy,
        tools=dict(capabilities.tools),
        cpu_flags=sorted({flag for flags in capabilities.cpu_flags.values() for flag in flags}),
        cpu_list=capabilities.cpu_list,
        topology_known=layout is not None and layout.known,
        slot_speeds=None
        if speeds is None
        else SlotSpeeds(
            slots=[SlotSpeed(nps=n, slow=s) for n, s in zip(speeds.nps, speeds.slow, strict=True)],
            mean=speeds.mean,
            spread=speeds.spread,
        ),
        blocks=[
            WorkerBlock(
                test=tests[test.id],
                block=block_of(block),
                build_log=block.log is not None,
                may_retry=user is not None and may_retry_block(user, token.user_id, test),
            )
            for block, test in blocked
        ],
        may_retry_all=may_retry_all,
        may_disable=user is not None
        and disable_level(user, token.user_id, worker.disabled_level) is not None,
        may_enable=user is not None
        and worker.disabled_level is not None
        and may_enable(user, token.user_id, worker.disabled_level),
        contribution=await _contribution(db, worker.id, now),
        live_batches=_live_batches(playing, activity.tests),
        batches=await _recent_batches(db, worker.id, playing, now, public=public),
    )
    return page.public_view() if public else page
