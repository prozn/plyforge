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
from plyforge.permissions import has_role
from plyforge.problems import RESPONSES, Problem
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


@router.delete("/{token_id}", status_code=HTTPStatus.NO_CONTENT)
async def revoke_worker_token(
    token_id: int, db: Db, services: ServicesDep, auditor: SessionAuditor
) -> None:
    """Revoke a worker token, so every worker connecting with it is refused from its next
    call. Its owner or an admin may. Its workers stay listed."""
    token = await db.get(models.WorkerToken, token_id, with_for_update=True)
    mine = token is not None and token.user_id == auditor.actor.id
    if (
        token is None
        or token.revoked_at is not None
        or not (mine or has_role(auditor.actor, models.Role.ADMIN))
    ):
        raise Problem(
            HTTPStatus.NOT_FOUND,
            "worker-token-not-found",
            f"There is no worker token {token_id}.",
        )
    token.revoked_at = services.clock.now()
    auditor.record(models.AuditAction.WORKER_TOKEN_REVOKED, of_worker_token(token))
    await db.commit()
