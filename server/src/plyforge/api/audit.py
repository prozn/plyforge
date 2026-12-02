"""The audit log: who changed what across the instance, for approvers and admins."""

from typing import TYPE_CHECKING

from fastapi import APIRouter
from sqlalchemy import ColumnElement, func, or_, select

from plyforge import models
from plyforge.accounts import named
from plyforge.api.deps import ApproverUser, Db
from plyforge.api.schemas import AuditEntry, AuditFiltersQuery, AuditPage
from plyforge.problems import RESPONSES

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.api.schemas import Paging

router = APIRouter(prefix="/api/v1/audit", tags=["audit"], responses=RESPONSES)


def entry_view(entry: models.AuditEntry) -> AuditEntry:
    return AuditEntry(
        id=entry.id,
        at=entry.at,
        # Their username now, or then if the account is gone.
        actor=entry.actor_name if entry.actor is None else entry.actor.username,
        token_label=entry.token_label,
        action=entry.action,
        subject_type=entry.subject_type,
        subject_id=entry.subject_id,
        subject_label=entry.subject_label,
        details=entry.details,
    )


async def entries_page(
    db: AsyncSession, conditions: list[ColumnElement[bool]], paging: Paging
) -> AuditPage:
    """One page of the entries meeting `conditions`, newest first: by when they happened,
    which can differ from the order concurrent requests committed them in."""
    total = await db.scalar(select(func.count()).select_from(models.AuditEntry).where(*conditions))
    entries = await db.scalars(
        select(models.AuditEntry)
        .where(*conditions)
        .order_by(models.AuditEntry.at.desc(), models.AuditEntry.id.desc())
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return AuditPage(
        items=[entry_view(e) for e in entries],
        total=total or 0,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.get("")
async def list_audit_entries(_: ApproverUser, db: Db, filters: AuditFiltersQuery) -> AuditPage:
    """Who changed what across the instance, newest first. Approvers and admins only.
    A test's own History (`/tests/{id}/audit`) also lists what its author and the
    instance did to it."""
    entry = models.AuditEntry
    conditions: list[ColumnElement[bool]] = [entry.in_log.is_(True)]
    if filters.action:
        conditions.append(entry.action.in_(filters.action))
    if filters.actor is not None:
        # By the account's name now, or then for an account since deleted.
        conditions.append(
            or_(
                entry.actor_id.in_(select(models.User.id).where(named(filters.actor))),
                func.lower(entry.actor_name) == filters.actor.lower(),
            )
        )
    if filters.subject_type is not None:
        conditions.append(entry.subject_type == filters.subject_type)
    if filters.subject_id is not None:
        conditions.append(entry.subject_id == filters.subject_id)
    return await entries_page(db, conditions, filters)
