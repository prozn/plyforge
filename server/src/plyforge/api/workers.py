"""Workers: which of them could play a test, and the Engines they are pinned to."""

import uuid
from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import select

from plyforge import models
from plyforge.api.deps import AdminAuditor, CurrentUser, Db, ServicesDep, find_engine
from plyforge.api.engines import profile_named
from plyforge.api.schemas import (
    Eligibility,
    EligibilityQuery,
    UnmetRequirement,
    WorkerEligibility,
    WorkerPins,
)
from plyforge.audit import of_worker
from plyforge.builds import BuildSnapshot
from plyforge.eligibility import Requirements, SideRequirements, pins_of, unmet
from plyforge.problems import RESPONSES, Problem
from plyforge.workers import LEASE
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
        .where(models.Worker.last_seen_at > services.clock.now() - LEASE)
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


async def _find_worker(db: Db, worker_id: uuid.UUID) -> models.Worker:
    worker = await db.get(models.Worker, worker_id)
    if worker is None:
        raise Problem(HTTPStatus.NOT_FOUND, "worker-not-found", f"There is no worker {worker_id}.")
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
