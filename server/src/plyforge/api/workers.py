"""Workers: the Workers table and worker page, which of them could play a test, and the
Engines they are pinned to."""

import uuid
from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import select

from plyforge import models
from plyforge.api.deps import (
    AdminAuditor,
    CurrentAuditor,
    CurrentUser,
    Db,
    ServicesDep,
    Viewer,
    find_engine,
)
from plyforge.api.engines import profile_named
from plyforge.api.schemas import (
    DisableWorker,
    Eligibility,
    EligibilityQuery,
    UnmetRequirement,
    WorkerDetail,
    WorkerEligibility,
    WorkerFiltersQuery,
    WorkerPage,
    WorkerPins,
    WorkerTotals,
)
from plyforge.api.tests import publish_test
from plyforge.api.worker_views import (
    blocked_tests,
    detail,
    disabled_view,
    publish_worker,
    section_page,
    totals,
    with_disabler,
    worker_not_found,
)
from plyforge.audit import Auditor, of_worker
from plyforge.builds import BuildSnapshot
from plyforge.eligibility import Requirement, Requirements, SideRequirements, pins_of, unmet
from plyforge.permissions import disable_level, may_enable, may_retry_block, may_retry_worker
from plyforge.problems import RESPONSES, Problem
from plyforge.services import Services
from plyforge.workers import block_not_found, inactive_since, retry_blocks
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
        with_disabler(
            select(models.Worker, models.User.username)
            .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
            .join(models.User, models.User.id == models.WorkerToken.user_id)
            .where(models.Worker.last_seen_at > await inactive_since(db, services.clock.now()))
        )
    )
    workers: list[WorkerEligibility] = []
    for worker, owner, disabled_by in rows:
        capabilities = Capabilities.model_validate(worker.capabilities)
        disabled = disabled_view(worker, disabled_by)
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
                ]
                + (
                    []
                    if disabled is None
                    else [
                        UnmetRequirement(
                            requirement=Requirement.DISABLED,
                            detail=f"Disabled by {disabled.by}: {disabled.reason}",
                        )
                    ]
                ),
            )
        )
    workers.sort(key=lambda w: (bool(w.unmet), w.name.lower()))
    return Eligibility(
        active=len(workers),
        qualifying=sum(not w.unmet for w in workers),
        workers=workers,
    )


# Before `/{worker_id}`, which would take its path.
@router.get("/totals")
async def get_worker_totals(_: Viewer, db: Db, services: ServicesDep) -> WorkerTotals:
    """The fleet at a glance: connected and playing workers, the threads they play on,
    and how many of the connected are Blocked or out of date."""
    return await totals(db, services.clock.now())


@router.get("")
async def list_workers(
    user: Viewer, db: Db, services: ServicesDep, filters: WorkerFiltersQuery
) -> WorkerPage:
    """One page of a section of the Workers table. Workers are never deleted."""
    return await section_page(db, user, filters, services.clock.now())


async def _find_worker(db: Db, worker_id: uuid.UUID, *, lock: bool = False) -> models.Worker:
    """The worker, locked if `lock`, so changes to it take turns."""
    worker = await db.get(models.Worker, worker_id, with_for_update=lock, populate_existing=lock)
    if worker is None:
        raise worker_not_found(worker_id)
    return worker


def _pins_view(worker: models.Worker) -> WorkerPins:
    return WorkerPins(engines=sorted(pins_of(worker)))


@router.get("/{worker_id}/pins")
async def get_worker_pins(worker_id: uuid.UUID, _: Viewer, db: Db) -> WorkerPins:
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


@router.get("/{worker_id}")
async def get_worker(
    worker_id: uuid.UUID, user: Viewer, db: Db, services: ServicesDep
) -> WorkerDetail:
    """The worker page."""
    return await detail(db, user, worker_id, services.clock.now())


async def _retry(
    db: Db,
    services: Services,
    auditor: Auditor,
    worker: models.Worker,
    blocked: list[tuple[models.TestBlock, models.Test]],
) -> WorkerDetail:
    """Clear the Blocks, tell the streams and return the worker page."""
    await retry_blocks(db, auditor, worker, blocked)
    await db.commit()
    for _, test in blocked:
        await publish_test(db, services, test.id)
    publish_worker(services, worker.id)
    return await detail(db, auditor.actor, worker.id, services.clock.now())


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
    return await _retry(db, services, auditor, worker, await blocked_tests(db, worker_id))


@router.post("/{worker_id}/blocks/{test_id}/retry")
async def retry_worker_block(
    worker_id: uuid.UUID, test_id: int, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> WorkerDetail:
    """Clear the worker's Block on one test. Open to the worker's owner, and to whoever
    may retry the test: its author, an Owner of its Engines and approvers. Returns the
    worker page."""
    worker = await _find_worker(db, worker_id)
    blocked = [(b, t) for b, t in await blocked_tests(db, worker_id) if t.id == test_id]
    if not blocked:
        raise block_not_found(worker_id, f"test {test_id}")
    [(_, test)] = blocked
    if not may_retry_block(auditor.actor, await _owner_id(db, worker), test):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "retry-forbidden",
            "Only the worker's owner, the test's author, an Owner of its Engine or an "
            "approver may retry it.",
        )
    return await _retry(db, services, auditor, worker, blocked)


async def _publish_disable(db: Db, services: Services, worker: models.Worker) -> None:
    """Tell the streams that the worker was disabled or re-enabled: the Workers pages,
    and the pages of the tests it holds a live lease on, whose workers tables show it."""
    publish_worker(services, worker.id)
    leased = await db.scalars(
        select(models.Batch.test_id)
        .distinct()
        .where(
            models.Batch.worker_id == worker.id,
            models.Batch.lease_expires_at > services.clock.now(),
        )
    )
    for test_id in leased.all():
        await publish_test(db, services, test_id)


@router.post("/{worker_id}/disable")
async def disable_worker(
    worker_id: uuid.UUID,
    body: DisableWorker,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
) -> WorkerDetail:
    """Disable the worker instance-wide, with a reason: it gets no more work until it is
    re-enabled, and stops its Batches at its next report, keeping the pairs it reported.
    Its results are untouched. Approvers disable any worker, at their level, even one its
    owner disabled; its owner, their own. Returns the worker page."""
    worker = await _find_worker(db, worker_id, lock=True)
    owner_id = await _owner_id(db, worker)
    if disable_level(auditor.actor, owner_id) is None:
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "disable-forbidden",
            "Only the worker's owner or an approver may disable it.",
        )
    level = disable_level(auditor.actor, owner_id, worker.disabled_level)
    if level is None:
        raise Problem(
            HTTPStatus.CONFLICT,
            "worker-already-disabled",
            f"Worker {worker.name} is already disabled.",
        )
    worker.disabled_at = services.clock.now()
    worker.disabled_reason = body.reason
    worker.disabled_by_id = auditor.actor.id
    worker.disabled_level = level
    auditor.record(
        models.AuditAction.WORKER_DISABLED,
        of_worker(worker),
        details={"reason": body.reason, "level": level},
    )
    await services.webhooks.emit(
        db,
        models.WebhookEventType.WORKER_DISABLED,
        worker=worker,
        details={"by": auditor.actor.username, "reason": body.reason},
    )
    await db.commit()
    await _publish_disable(db, services, worker)
    return await detail(db, auditor.actor, worker.id, services.clock.now())


@router.post("/{worker_id}/enable")
async def enable_worker(
    worker_id: uuid.UUID, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> WorkerDetail:
    """Re-enable a disabled worker, so it may be given work again at its next request.
    Only the level that disabled it may: its owner, or an approver. Returns the worker
    page."""
    worker = await _find_worker(db, worker_id, lock=True)
    level = worker.disabled_level
    if level is None:
        raise Problem(
            HTTPStatus.CONFLICT, "worker-not-disabled", f"Worker {worker.name} isn't disabled."
        )
    if not may_enable(auditor.actor, await _owner_id(db, worker), level):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "enable-forbidden",
            "Only the worker's owner may re-enable it."
            if level == models.DisableLevel.OWNER
            else "Only an approver may re-enable a worker an approver disabled.",
        )
    auditor.record(
        models.AuditAction.WORKER_ENABLED,
        of_worker(worker),
        details={"reason": worker.disabled_reason, "level": level},
    )
    worker.disabled_at = worker.disabled_reason = None
    worker.disabled_by_id = worker.disabled_level = None
    await services.webhooks.emit(
        db,
        models.WebhookEventType.WORKER_ENABLED,
        worker=worker,
        details={"by": auditor.actor.username},
    )
    await db.commit()
    await _publish_disable(db, services, worker)
    return await detail(db, auditor.actor, worker.id, services.clock.now())
