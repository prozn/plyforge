"""Workers: which of them could play a test."""

from fastapi import APIRouter
from sqlalchemy import select

from plyforge import models
from plyforge.api.deps import CurrentUser, Db, ServicesDep
from plyforge.api.engines import find_engine
from plyforge.api.schemas import (
    Eligibility,
    EligibilityQuery,
    UnmetRequirement,
    WorkerEligibility,
)
from plyforge.eligibility import Requirements, unmet
from plyforge.problems import RESPONSES
from plyforge.workers import LEASE
from plyforge_protocol import Capabilities

router = APIRouter(prefix="/api/v1/workers", tags=["workers"], responses=RESPONSES)


# Not paged: one row per active worker, which the test form summarises whole.
@router.get("/eligibility")
async def get_eligibility(
    query: EligibilityQuery, _: CurrentUser, db: Db, services: ServicesDep
) -> Eligibility:
    """Which active workers could play a test of the Engine with these settings, and the
    requirements each of the others fails."""
    engine = await find_engine(db, query.engine)
    profile = next(p for p in engine.build_profiles if p.is_default)
    requirements = Requirements.build(
        [profile], [query.dev_threads, query.base_threads], query.syzygy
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
                    for u in unmet(capabilities, requirements)
                ],
            )
        )
    workers.sort(key=lambda w: (bool(w.unmet), w.name.lower()))
    return Eligibility(
        active=len(workers),
        qualifying=sum(not w.unmet for w in workers),
        workers=workers,
    )
