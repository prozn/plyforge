"""Workers: the Workers table and worker page, which of them could play a test, and the
Engines they are pinned to."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import lazyload

from plyforge import models, pace
from plyforge.api.deps import (
    AdminAuditor,
    CurrentAuditor,
    CurrentUser,
    Db,
    ServicesDep,
    find_engine,
)
from plyforge.api.engines import profile_named
from plyforge.api.schemas import (
    Contribution,
    Eligibility,
    EligibilityQuery,
    UnmetRequirement,
    WorkerBatch,
    WorkerBatchStatus,
    WorkerBlock,
    WorkerCoreClass,
    WorkerDetail,
    WorkerEligibility,
    WorkerFiltersQuery,
    WorkerPage,
    WorkerPins,
    WorkerProblem,
    WorkerRow,
    WorkerSection,
    WorkerState,
    WorkerTest,
    WorkerTotals,
    WorkerUpdated,
)
from plyforge.api.tests import block_of, publish_test
from plyforge.audit import Auditor, of_worker
from plyforge.builds import BuildSnapshot
from plyforge.eligibility import Requirements, SideRequirements, pins_of, unmet
from plyforge.permissions import may_retry, may_retry_worker
from plyforge.problems import RESPONSES, Problem
from plyforge.services import Services
from plyforge.workers import SERVER_VERSION, inactive_since, reset_time_loss_counts
from plyforge_protocol import Capabilities

router = APIRouter(prefix="/api/v1/workers", tags=["workers"], responses=RESPONSES)


# Not paged: one row per active worker, which the test form summarises whole.
@router.get("/eligibility")
async def get_eligibility(
    query: EligibilityQuery, _: CurrentUser, db: Db, services: ServicesDep
) -> Eligibility:
    """Which active workers could play a test of the Engines with these settings, and the
    requirements each of the others fails."""
    dev_engine = await find_engine(db, query.engine)
    base_engine = (
        dev_engine if query.base_engine is None else await find_engine(db, query.base_engine)
    )
    requirements = Requirements.build(
        SideRequirements(
            engine_slug=dev_engine.slug,
            build=BuildSnapshot.of(profile_named(dev_engine, query.dev_profile)),
            threads=query.dev_threads,
            hash_mb=query.dev_hash,
        ),
        SideRequirements(
            engine_slug=base_engine.slug,
            build=BuildSnapshot.of(profile_named(base_engine, query.base_profile)),
            threads=query.base_threads,
            hash_mb=query.base_hash,
        ),
        query.syzygy,
    )
    rows = await db.execute(
        select(models.Worker, models.User.username)
        .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
        .join(models.User, models.User.id == models.WorkerToken.user_id)
        .where(models.Worker.last_seen_at > await inactive_since(db, services.clock.now()))
    )
    workers: list[WorkerEligibility] = []
    for worker, owner in rows:
        capabilities = Capabilities.model_validate(worker.capabilities)
        workers.append(
            WorkerEligibility(
                id=worker.id,
                name=worker.name,
                owner=owner,
                os=capabilities.os,
                threads=capabilities.threads,
                unmet=[
                    UnmetRequirement(requirement=u.requirement, detail=u.detail)
                    for u in unmet(capabilities, requirements, pins_of(worker))
                ],
            )
        )
    workers.sort(key=lambda w: (bool(w.unmet), w.name.lower()))
    return Eligibility(
        active=len(workers),
        qualifying=sum(not w.unmet for w in workers),
        workers=workers,
    )


# A worker whose slowest slot benched more than this share below its fastest has
# uneven speed.
UNEVEN_SPEED = 0.15
# The 8 newest Batches show on the worker page.
RECENT_BATCHES = 8
# The worker page charts the games of this many days.
CONTRIBUTION_DAYS = 14


@dataclass(frozen=True)
class _Listed:
    """A worker with the member and worker token it connects with."""

    worker: models.Worker
    owner: str
    token: models.WorkerToken


def _listed() -> Select[models.Worker, str, models.WorkerToken]:
    return (
        select(models.Worker, models.User.username, models.WorkerToken)
        .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
        .join(models.User, models.User.id == models.WorkerToken.user_id)
    )


@dataclass(frozen=True)
class _Activity:
    """What the rows of some workers need beyond the workers themselves."""

    playing: dict[uuid.UUID, models.Batch]
    tests: dict[int, WorkerTest]
    blocks: dict[uuid.UUID, int]
    games_7d: dict[uuid.UUID, int]
    nps_factors: dict[uuid.UUID, float]
    max_nps_factor: float


async def worker_tests(db: Db, test_ids: set[int]) -> dict[int, WorkerTest]:
    rows = await db.execute(
        select(
            models.Test.id,
            models.Test.type,
            models.Test.title,
            models.Engine.slug,
            models.Test.dev_ref,
        )
        .join(models.Engine, models.Engine.id == models.Test.dev_engine_id)
        .where(models.Test.id.in_(test_ids))
    )
    return {
        test_id: WorkerTest(id=test_id, type=type_, title=title, engine=slug, dev_ref=ref)
        for test_id, type_, title, slug, ref in rows
    }


async def _activity(db: Db, ids: list[uuid.UUID], now: datetime) -> _Activity:
    leased = await db.scalars(
        select(models.Batch).where(
            models.Batch.worker_id.in_(ids), models.Batch.lease_expires_at > now
        )
    )
    playing = {batch.worker_id: batch for batch in pace.playing(leased, now)}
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
        tests=await worker_tests(db, {batch.test_id for batch in playing.values()}),
        blocks={worker_id: int(count) for worker_id, count in blocks},
        games_7d={worker_id: int(total or 0) for worker_id, total in games},
        nps_factors={worker_id: factor for worker_id, factor in factors if factor is not None},
        max_nps_factor=settings.max_nps_factor,
    )


def _problems(
    capabilities: Capabilities,
    slot_nps: list[float] | None,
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
    if slot_nps and min(slot_nps) < max(slot_nps) * (1 - UNEVEN_SPEED):
        problems.append(WorkerProblem.UNEVEN_SPEED)
    if factor is not None and factor > max_factor:
        problems.append(WorkerProblem.TOO_SLOW)
    return problems


def _row(listed: _Listed, activity: _Activity, active: bool) -> WorkerRow:
    worker = listed.worker
    capabilities = Capabilities.model_validate(worker.capabilities)
    batch = activity.playing.get(worker.id) if active else None
    state = WorkerState.OFFLINE
    if active:
        state = WorkerState.IDLE if batch is None else WorkerState.PLAYING
    blocks = activity.blocks.get(worker.id, 0)
    layout = capabilities.topology
    return WorkerRow(
        id=worker.id,
        name=worker.name,
        owner=listed.owner,
        token=listed.token.label,
        token_revoked=listed.token.revoked_at is not None,
        state=state,
        current_test=None if batch is None else activity.tests.get(batch.test_id),
        cpu=capabilities.cpu,
        os=capabilities.os,
        arch=capabilities.arch,
        threads=capabilities.threads,
        core_classes=[]
        if layout is None
        else [
            WorkerCoreClass(name=c.name, cores=c.cores, cpus=c.cpus, in_use=c.in_use)
            for c in layout.classes
        ],
        bench_nps=None if not worker.slot_nps else sum(worker.slot_nps) / len(worker.slot_nps),
        version=worker.version,
        out_of_date=worker.version != SERVER_VERSION,
        games_7d=activity.games_7d.get(worker.id, 0),
        last_seen_at=worker.last_seen_at,
        block_count=blocks,
        problems=_problems(
            capabilities,
            worker.slot_nps,
            blocks,
            activity.nps_factors.get(worker.id),
            activity.max_nps_factor,
        ),
    )


async def _rows(db: Db, listed: list[_Listed], now: datetime, active: bool) -> list[WorkerRow]:
    activity = await _activity(db, [entry.worker.id for entry in listed], now)
    return [_row(entry, activity, active) for entry in listed]


# Before `/{worker_id}`, which would take its path.
@router.get("/totals")
async def get_worker_totals(_: CurrentUser, db: Db, services: ServicesDep) -> WorkerTotals:
    """The fleet at a glance: connected and playing workers, the threads they play on,
    and how many of the connected are Blocked or out of date."""
    now = services.clock.now()
    rows = await db.execute(
        _listed().where(models.Worker.last_seen_at > await inactive_since(db, now))
    )
    connected = [worker for worker, _, _ in rows]
    activity = await _activity(db, [worker.id for worker in connected], now)
    return WorkerTotals(
        connected=len(connected),
        playing=len(activity.playing),
        threads_busy=sum(batch.concurrency for batch in activity.playing.values()),
        blocked=sum(1 for worker in connected if activity.blocks.get(worker.id)),
        out_of_date=sum(1 for worker in connected if worker.version != SERVER_VERSION),
        server_version=SERVER_VERSION,
    )


@router.get("")
async def list_workers(
    user: CurrentUser, db: Db, services: ServicesDep, filters: WorkerFiltersQuery
) -> WorkerPage:
    """One page of a section of the Workers table. Workers are never deleted."""
    now = services.clock.now()
    since = await inactive_since(db, now)
    query = _listed()
    if filters.mine:
        query = query.where(models.WorkerToken.user_id == user.id)
    if filters.section == WorkerSection.ACTIVE:
        rows = await db.execute(query.where(models.Worker.last_seen_at > since))
        listed = [_Listed(worker, owner, token) for worker, owner, token in rows]
        active = await _rows(db, listed, now, active=True)
        active.sort(key=lambda w: (w.state != WorkerState.PLAYING, w.name.lower(), str(w.id)))
        page = active[filters.offset : filters.offset + filters.limit]
        return WorkerPage(items=page, total=len(active), limit=filters.limit, offset=filters.offset)
    query = query.where(models.Worker.last_seen_at <= since)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = await db.execute(
        query.order_by(models.Worker.last_seen_at.desc(), models.Worker.id)
        .limit(filters.limit)
        .offset(filters.offset)
    )
    listed = [_Listed(worker, owner, token) for worker, owner, token in rows]
    return WorkerPage(
        items=await _rows(db, listed, now, active=False),
        total=total or 0,
        limit=filters.limit,
        offset=filters.offset,
    )


def _not_found(worker_id: uuid.UUID) -> Problem:
    return Problem(HTTPStatus.NOT_FOUND, "worker-not-found", f"There is no worker {worker_id}.")


async def _find_worker(db: Db, worker_id: uuid.UUID) -> models.Worker:
    worker = await db.get(models.Worker, worker_id)
    if worker is None:
        raise _not_found(worker_id)
    return worker


def _pins_view(worker: models.Worker) -> WorkerPins:
    return WorkerPins(engines=sorted(pins_of(worker)))


@router.get("/{worker_id}/pins")
async def get_worker_pins(worker_id: uuid.UUID, _: CurrentUser, db: Db) -> WorkerPins:
    """The Engines the worker is pinned to."""
    return _pins_view(await _find_worker(db, worker_id))


@router.put("/{worker_id}/pins")
async def set_worker_pins(
    worker_id: uuid.UUID, body: WorkerPins, db: Db, auditor: AdminAuditor
) -> WorkerPins:
    """Pin the worker to these Engines, replacing its pins, so it plays only their tests;
    none lets it play any test. Admins only. Applies from its next Batch."""
    worker = await _find_worker(db, worker_id)
    before = _pins_view(worker).engines
    worker.pinned_engines = [await find_engine(db, slug) for slug in dict.fromkeys(body.engines)]
    after = _pins_view(worker)
    if after.engines != before:
        auditor.record(
            models.AuditAction.WORKER_PINS_CHANGED,
            of_worker(worker),
            details={"engines": {"from": list(before), "to": list(after.engines)}},
        )
    await db.commit()
    return after


def publish_worker(services: Services, worker_id: uuid.UUID) -> None:
    """Tell the instance's event stream the worker changed. Call it once the change is
    committed."""
    services.events.publish(None, WorkerUpdated(worker_id=worker_id))


async def _contribution(db: Db, worker_id: uuid.UUID, now: datetime) -> Contribution:
    games = models.Batch.wins + models.Batch.losses + models.Batch.draws
    mine = models.Batch.worker_id == worker_id
    seconds = func.extract("epoch", models.Batch.reported_at - models.Batch.created_at)
    total, games_7d, games_30d, cpu_seconds = (
        await db.execute(
            select(
                func.coalesce(func.sum(games), 0),
                func.coalesce(
                    func.sum(games).filter(models.Batch.reported_at > now - timedelta(days=7)), 0
                ),
                func.coalesce(
                    func.sum(games).filter(models.Batch.reported_at > now - timedelta(days=30)), 0
                ),
                func.coalesce(func.sum(models.Batch.concurrency * seconds), 0),
            ).where(mine, models.Batch.reported_at.is_not(None))
        )
    ).one()
    today = now.astimezone(UTC).date()
    first = datetime.combine(today - timedelta(days=CONTRIBUTION_DAYS - 1), time(), UTC)
    per_day = [0] * CONTRIBUTION_DAYS
    recent = await db.execute(
        select(models.Batch.reported_at, games).where(mine, models.Batch.reported_at >= first)
    )
    for reported_at, played in recent:
        if reported_at is None:
            continue
        index = (reported_at.astimezone(UTC).date() - first.date()).days
        if 0 <= index < CONTRIBUTION_DAYS:
            per_day[index] += played
    return Contribution(
        games=int(total),
        games_7d=int(games_7d),
        games_30d=int(games_30d),
        cpu_hours=float(cpu_seconds) / 3600,
        games_per_day=per_day,
    )


def _batch_status(batch: models.Batch, now: datetime, blocked_tests: set[int]) -> WorkerBatchStatus:
    """A Block ends its Batch's lease at once, so an unfinished Batch of a test the
    worker is Blocked from ended for that, not by running out."""
    if pace.finished_pairs(batch) >= batch.pair_count:
        return WorkerBatchStatus.FINISHED
    if now < batch.lease_expires_at:
        return WorkerBatchStatus.PLAYING
    if batch.test_id in blocked_tests:
        return WorkerBatchStatus.BLOCKED
    return WorkerBatchStatus.EXPIRED


async def _recent_batches(db: Db, worker_id: uuid.UUID, now: datetime) -> list[WorkerBatch]:
    batches = list(
        await db.scalars(
            select(models.Batch)
            .where(models.Batch.worker_id == worker_id)
            .order_by(models.Batch.id.desc())
            .limit(RECENT_BATCHES)
        )
    )
    tests = await worker_tests(db, {batch.test_id for batch in batches})
    blocked = set(
        await db.scalars(
            select(models.TestBlock.test_id).where(models.TestBlock.worker_id == worker_id)
        )
    )
    return [
        WorkerBatch(
            id=batch.id,
            test=tests[batch.test_id],
            pairs=batch.pair_count,
            finished_pairs=pace.finished_pairs(batch),
            wins=batch.wins,
            losses=batch.losses,
            draws=batch.draws,
            status=_batch_status(batch, now, blocked),
            created_at=batch.created_at,
            reported_at=batch.reported_at,
        )
        for batch in batches
    ]


async def _blocked_tests(
    db: Db, worker_id: uuid.UUID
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


async def _detail(db: Db, user: models.User, worker_id: uuid.UUID, now: datetime) -> WorkerDetail:
    found = (await db.execute(_listed().where(models.Worker.id == worker_id))).one_or_none()
    if found is None:
        raise _not_found(worker_id)
    worker, owner, token = found
    since = await inactive_since(db, now)
    activity = await _activity(db, [worker.id], now)
    row = _row(_Listed(worker, owner, token), activity, active=worker.last_seen_at > since)
    capabilities = Capabilities.model_validate(worker.capabilities)
    blocked = await _blocked_tests(db, worker.id)
    tests = await worker_tests(db, {test.id for _, test in blocked})
    may_retry_all = may_retry_worker(user, token.user_id)
    layout = capabilities.topology
    return WorkerDetail(
        **row.model_dump(),
        created_at=worker.created_at,
        cpus=capabilities.cpus,
        ram_mb=capabilities.ram_mb,
        syzygy=capabilities.syzygy,
        tools=dict(capabilities.tools),
        cpu_flags=sorted({flag for flags in capabilities.cpu_flags.values() for flag in flags}),
        cpu_list=capabilities.cpu_list,
        class_cpus=[] if layout is None else [c.cpu_list for c in layout.classes],
        topology_known=layout is not None and layout.known,
        slot_nps=worker.slot_nps,
        blocks=[
            WorkerBlock(
                test=tests[test.id],
                block=block_of(block),
                build_log=block.log is not None,
                may_retry=may_retry_all or may_retry(user, test),
            )
            for block, test in blocked
        ],
        may_retry_all=may_retry_all,
        contribution=await _contribution(db, worker.id, now),
        batches=await _recent_batches(db, worker.id, now),
    )


@router.get("/{worker_id}")
async def get_worker(
    worker_id: uuid.UUID, user: CurrentUser, db: Db, services: ServicesDep
) -> WorkerDetail:
    """The worker page."""
    return await _detail(db, user, worker_id, services.clock.now())


async def _unblock(
    db: Db,
    services: Services,
    auditor: Auditor,
    worker: models.Worker,
    blocked: list[tuple[models.TestBlock, models.Test]],
) -> None:
    """Clear the Blocks, recording each in its test's History, and tell the streams."""
    for block, test in blocked:
        await db.delete(block)
        auditor.test_change(
            models.AuditAction.TEST_WORKER_UNBLOCKED,
            test,
            details={"worker_id": str(worker.id), "worker": worker.name, "by": "retry"},
        )
        await reset_time_loss_counts(db, worker.id, test.id)
    await db.commit()
    for _, test in blocked:
        await publish_test(db, services, test.id)
    publish_worker(services, worker.id)


async def _owner_id(db: Db, worker: models.Worker) -> int:
    token = await db.get_one(models.WorkerToken, worker.token_id)
    return token.user_id


@router.post("/{worker_id}/retry")
async def retry_worker_blocks(
    worker_id: uuid.UUID, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> WorkerDetail:
    """Clear every Block of the worker, so it may be given those tests' Batches again.
    Open to the worker's owner and approvers. Returns the worker page."""
    worker = await _find_worker(db, worker_id)
    if not may_retry_worker(auditor.actor, await _owner_id(db, worker)):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "retry-forbidden",
            "Only the worker's owner or an approver may retry all its Blocks.",
        )
    await _unblock(db, services, auditor, worker, await _blocked_tests(db, worker_id))
    return await _detail(db, auditor.actor, worker_id, services.clock.now())


@router.post("/{worker_id}/blocks/{test_id}/retry")
async def retry_worker_block(
    worker_id: uuid.UUID, test_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> WorkerDetail:
    """Clear the worker's Block on one test. Open to the worker's owner, and to whoever
    may retry the test: its author, an Owner of its Engines and approvers. Returns the
    worker page."""
    worker = await _find_worker(db, worker_id)
    blocked = [(b, t) for b, t in await _blocked_tests(db, worker_id) if t.id == test_id]
    if not blocked:
        raise Problem(
            HTTPStatus.NOT_FOUND,
            "block-not-found",
            f"No worker {worker_id} is Blocked from test {test_id}.",
        )
    [(_, test)] = blocked
    actor = auditor.actor
    if not (may_retry_worker(actor, await _owner_id(db, worker)) or may_retry(actor, test)):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "retry-forbidden",
            "Only the worker's owner, the test's author, an Owner of its Engine or an "
            "approver may retry it.",
        )
    await _unblock(db, services, auditor, worker, blocked)
    return await _detail(db, actor, worker_id, services.clock.now())
