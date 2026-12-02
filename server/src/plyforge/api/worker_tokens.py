"""Worker tokens: the secrets a member's workers connect with."""

from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import func, select

from plyforge import models
from plyforge.api.deps import CurrentUser, Db, ServicesDep, SessionAuditor
from plyforge.api.schemas import (
    NewWorkerToken,
    PagingQuery,
    WorkerToken,
    WorkerTokenCreate,
    WorkerTokenPage,
)
from plyforge.audit import of_worker_token
from plyforge.problems import RESPONSES
from plyforge.workers import new_worker_token, worker_token_hash

router = APIRouter(prefix="/api/v1/worker-tokens", tags=["workers"], responses=RESPONSES)


@router.post("", status_code=HTTPStatus.CREATED)
async def create_worker_token(
    body: WorkerTokenCreate, db: Db, services: ServicesDep, auditor: SessionAuditor
) -> NewWorkerToken:
    """Create a worker token. Its secret is in this reply only; the instance keeps a hash."""
    secret = new_worker_token()
    token = models.WorkerToken(
        token_hash=worker_token_hash(services, secret),
        label=body.label,
        user_id=auditor.actor.id,
        created_at=services.clock.now(),
    )
    db.add(token)
    await db.flush()
    auditor.record(models.AuditAction.WORKER_TOKEN_CREATED, of_worker_token(token))
    await db.commit()
    return NewWorkerToken(
        id=token.id,
        label=token.label,
        created_at=token.created_at,
        last_used_at=None,
        token=secret,
    )


@router.get("")
async def list_worker_tokens(user: CurrentUser, db: Db, paging: PagingQuery) -> WorkerTokenPage:
    """The signed-in member's worker tokens that still connect workers."""
    mine = (models.WorkerToken.user_id == user.id) & models.WorkerToken.revoked_at.is_(None)
    total = await db.scalar(select(func.count()).where(mine)) or 0
    tokens = await db.scalars(
        select(models.WorkerToken)
        .where(mine)
        .order_by(models.WorkerToken.id)
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return WorkerTokenPage(
        items=[WorkerToken.model_validate(t) for t in tokens],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )
