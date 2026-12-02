"""Invites: single-use links an admin makes for people to join with a role."""

from datetime import timedelta
from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import func, select

from plyforge import models
from plyforge.accounts import new_link_token, public_link
from plyforge.api.deps import AdminAuditor, AdminUser, Db, ServicesDep
from plyforge.api.schemas import Invite, InviteCreate, InvitePage, NewInvite, PagingQuery
from plyforge.audit import of_invite
from plyforge.problems import RESPONSES, Problem

router = APIRouter(prefix="/api/v1/invites", tags=["users"], responses=RESPONSES)


def _invite_view(invite: models.Invite) -> Invite:
    return Invite(
        id=invite.id,
        role=invite.role,
        created_by=invite.created_by.username,
        created_at=invite.created_at,
        expires_at=invite.expires_at,
    )


@router.post("", status_code=HTTPStatus.CREATED)
async def create_invite(
    body: InviteCreate, db: Db, services: ServicesDep, auditor: AdminAuditor
) -> NewInvite:
    """Create an Invite. Whoever opens its link joins with its role without waiting for
    approval, even while registration is closed. Its link is in this reply only."""
    token, token_hash = new_link_token(services)
    now = services.clock.now()
    invite = models.Invite(
        token_hash=token_hash,
        role=body.role,
        created_by=auditor.actor,
        created_at=now,
        expires_at=now + timedelta(days=body.expires_in_days),
    )
    db.add(invite)
    await db.flush()
    auditor.record(
        models.AuditAction.INVITE_CREATED,
        of_invite(invite),
        details={"role": invite.role, "expires_at": invite.expires_at.isoformat()},
    )
    await db.commit()
    return NewInvite(
        **_invite_view(invite).model_dump(), link=public_link(services, "register", "invite", token)
    )


@router.get("")
async def list_invites(_: AdminUser, db: Db, paging: PagingQuery) -> InvitePage:
    """The Invites nobody has used, newest first, including expired ones."""
    unused = models.Invite.used_at.is_(None)
    total = await db.scalar(select(func.count()).where(unused)) or 0
    invites = await db.scalars(
        select(models.Invite)
        .where(unused)
        .order_by(models.Invite.id.desc())
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return InvitePage(
        items=[_invite_view(i) for i in invites],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.delete("/{invite_id}", status_code=HTTPStatus.NO_CONTENT)
async def revoke_invite(invite_id: int, db: Db, auditor: AdminAuditor) -> None:
    """Revoke an unused Invite, so its link stops working."""
    # Locked, so an Invite being used at this moment is either used or revoked.
    invite = await db.get(models.Invite, invite_id, with_for_update=True)
    if invite is None or invite.used_at is not None:
        raise Problem(
            HTTPStatus.NOT_FOUND, "invite-not-found", f"There is no unused Invite {invite_id}."
        )
    auditor.record(models.AuditAction.INVITE_REVOKED, of_invite(invite))
    await db.delete(invite)
    await db.commit()
