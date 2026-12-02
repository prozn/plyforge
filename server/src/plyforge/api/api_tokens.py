"""API tokens: the secrets members script the instance with."""

from datetime import timedelta
from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import func, select

from plyforge import models
from plyforge.accounts import named
from plyforge.api.deps import CurrentUser, Db, ServicesDep, SessionAuditor
from plyforge.api.schemas import (
    ApiToken,
    ApiTokenCreate,
    ApiTokenFiltersQuery,
    ApiTokenPage,
    NewApiToken,
)
from plyforge.api_tokens import api_token_hash, new_api_token
from plyforge.audit import of_api_token
from plyforge.permissions import has_role
from plyforge.problems import RESPONSES, Problem

router = APIRouter(prefix="/api/v1/api-tokens", tags=["users"], responses=RESPONSES)


@router.post("", status_code=HTTPStatus.CREATED)
async def create_api_token(
    body: ApiTokenCreate, db: Db, services: ServicesDep, auditor: SessionAuditor
) -> NewApiToken:
    """Create an API token for the signed-in member. Its secret is in this reply only;
    the instance keeps a hash."""
    secret = new_api_token()
    now = services.clock.now()
    token = models.ApiToken(
        token_hash=api_token_hash(services, secret),
        label=body.label,
        scope=body.scope,
        user_id=auditor.actor.id,
        created_at=now,
        expires_at=None if body.expires_in_days is None else now + timedelta(body.expires_in_days),
    )
    db.add(token)
    await db.flush()
    created = ApiToken.model_validate(token)
    auditor.record(
        models.AuditAction.API_TOKEN_CREATED,
        of_api_token(token),
        details=created.model_dump(mode="json", include={"scope", "expires_at"}),
    )
    await db.commit()
    return NewApiToken(**created.model_dump(), token=secret)


@router.get("")
async def list_api_tokens(user: CurrentUser, db: Db, filters: ApiTokenFiltersQuery) -> ApiTokenPage:
    """A member's API tokens that aren't revoked, expired ones included: the signed-in
    member's own, or with `username` another member's, for admins to revoke."""
    owner_id = user.id
    if filters.username is not None and filters.username.lower() != user.username.lower():
        if not has_role(user, models.Role.ADMIN):
            raise Problem(HTTPStatus.FORBIDDEN, "admin-only", "Only admins may do that.")
        owner_id = await db.scalar(select(models.User.id).where(named(filters.username)))
        if owner_id is None:
            raise Problem(
                HTTPStatus.NOT_FOUND, "user-not-found", f"There is no account {filters.username}."
            )
    theirs = (models.ApiToken.user_id == owner_id) & models.ApiToken.revoked_at.is_(None)
    total = await db.scalar(select(func.count()).where(theirs)) or 0
    tokens = await db.scalars(
        select(models.ApiToken)
        .where(theirs)
        .order_by(models.ApiToken.id)
        .limit(filters.limit)
        .offset(filters.offset)
    )
    return ApiTokenPage(
        items=[ApiToken.model_validate(t) for t in tokens],
        total=total,
        limit=filters.limit,
        offset=filters.offset,
    )


@router.delete("/{token_id}", status_code=HTTPStatus.NO_CONTENT)
async def revoke_api_token(
    token_id: int, db: Db, services: ServicesDep, auditor: SessionAuditor
) -> None:
    """Revoke an API token, so it stops working at once and the event streams open with
    it end. Its owner or an admin may."""
    token = await db.get(models.ApiToken, token_id, with_for_update=True)
    mine = token is not None and token.user_id == auditor.actor.id
    if (
        token is None
        or token.revoked_at is not None
        or not (mine or has_role(auditor.actor, models.Role.ADMIN))
    ):
        raise Problem(
            HTTPStatus.NOT_FOUND, "api-token-not-found", f"There is no API token {token_id}."
        )
    token.revoked_at = services.clock.now()
    auditor.record(models.AuditAction.API_TOKEN_REVOKED, of_api_token(token))
    await db.commit()
    services.events.end_streams_of(token.token_hash)
