"""Accounts: listing them, and an admin's approvals, role changes, datagen permissions,
deactivations and password-reset links."""

from http import HTTPStatus

from fastapi import APIRouter
from sqlalchemy import delete, func, select

from plyforge import models
from plyforge.accounts import (
    RESET_LIFETIME,
    deactivate,
    lock_active_admins,
    named,
    new_link_token,
    public_link,
)
from plyforge.api.deps import AdminAuditor, Db, ServicesDep, Viewer
from plyforge.api.paging import paged
from plyforge.api.schemas import (
    NewPasswordReset,
    User,
    UserFiltersQuery,
    UserPage,
    UserProfile,
    UserUpdate,
)
from plyforge.api.user_views import profile
from plyforge.audit import Auditor, of_user
from plyforge.permissions import has_role
from plyforge.problems import RESPONSES, Problem

router = APIRouter(prefix="/api/v1/users", tags=["users"], responses=RESPONSES)


@router.get("")
async def list_users(user: Viewer, db: Db, filters: UserFiltersQuery) -> UserPage:
    conditions = []
    if filters.status:
        conditions.append(models.User.status.in_(filters.status))
    if user is None or not has_role(user, models.Role.ADMIN):
        conditions.append(models.User.status != models.UserStatus.PENDING)
    return await paged(
        db,
        select(models.User).where(*conditions).order_by(func.lower(models.User.username)),
        filters,
        UserPage,
        User.model_validate,
    )


@router.get("/{username}")
async def get_user(username: str, viewer: Viewer, db: Db, services: ServicesDep) -> UserProfile:
    """A member's user page: their contribution, per worker token too, their workers and
    the Engines they own. Accounts awaiting approval have none."""
    return await profile(db, username, services.clock.now(), public=viewer is None)


async def _find_user(db: Db, username: str) -> models.User:
    user = await db.scalar(select(models.User).where(named(username)).with_for_update())
    if user is None:
        raise Problem(HTTPStatus.NOT_FOUND, "user-not-found", f"There is no account {username}.")
    return user


@router.patch("/{username}")
async def update_user(
    username: str, body: UserUpdate, db: Db, services: ServicesDep, auditor: AdminAuditor
) -> User:
    """Change an account's role, grant or revoke its datagen permission, approve it,
    deactivate it or reactivate it. Admins only; the instance always keeps at least one
    active admin."""
    admins = await lock_active_admins(db)
    user = await _find_user(db, username)
    leaves = (
        body.role not in {None, models.Role.ADMIN} or body.status == models.UserStatus.DEACTIVATED
    )
    if leaves and admins == [user.id]:
        raise Problem(
            HTTPStatus.CONFLICT,
            "last-admin",
            f"{user.username} is the only active admin. Make someone else an admin first.",
        )
    role, status, had_permission = user.role, user.status, user.datagen_permission
    if body.role is not None:
        user.role = body.role
    if body.datagen_permission is not None:
        user.datagen_permission = body.datagen_permission
    if body.status == models.UserStatus.ACTIVE:
        user.status = models.UserStatus.ACTIVE
    elif body.status == models.UserStatus.DEACTIVATED and user.status != body.status:
        await deactivate(db, services, user)
    _audit_update(auditor, user, role, status, had_permission=had_permission)
    await db.commit()
    return User.model_validate(user)


def _audit_update(
    auditor: Auditor,
    user: models.User,
    role: models.Role,
    status: models.UserStatus,
    *,
    had_permission: bool,
) -> None:
    """Record how an update changed the account, which was `role` and `status` before, and
    was granted the datagen permission if `had_permission`."""
    subject = of_user(user)
    if user.status != status:
        action = {
            (models.UserStatus.PENDING, models.UserStatus.ACTIVE): models.AuditAction.USER_APPROVED,
            (
                models.UserStatus.DEACTIVATED,
                models.UserStatus.ACTIVE,
            ): models.AuditAction.USER_REACTIVATED,
        }.get((status, user.status), models.AuditAction.USER_DEACTIVATED)
        auditor.record(action, subject)
    if user.role != role:
        auditor.record(
            models.AuditAction.USER_ROLE_CHANGED,
            subject,
            details={"role": {"from": role, "to": user.role}},
        )
    if user.datagen_permission != had_permission:
        auditor.record(
            models.AuditAction.USER_DATAGEN_GRANTED
            if user.datagen_permission
            else models.AuditAction.USER_DATAGEN_REVOKED,
            subject,
        )


@router.delete("/{username}", status_code=HTTPStatus.NO_CONTENT)
async def reject_user(username: str, db: Db, auditor: AdminAuditor) -> None:
    """Reject a pending account, deleting it so the username can register again. Other
    accounts are deactivated, never deleted. Admins only."""
    user = await _find_user(db, username)
    if user.status != models.UserStatus.PENDING:
        raise Problem(
            HTTPStatus.CONFLICT,
            "user-not-pending",
            f"{user.username} isn't awaiting approval. Deactivate the account instead: "
            "accounts are never deleted.",
        )
    auditor.record(models.AuditAction.USER_REJECTED, of_user(user))
    await db.delete(user)
    await db.commit()


@router.post("/{username}/password-reset", status_code=HTTPStatus.CREATED)
async def create_password_reset(
    username: str, db: Db, services: ServicesDep, auditor: AdminAuditor
) -> NewPasswordReset:
    """Make a one-time link that sets a new password for the account, replacing any
    earlier one. Setting it signs the account out everywhere. Admins only."""
    user = await _find_user(db, username)
    if user.status == models.UserStatus.DEACTIVATED:
        raise Problem(
            HTTPStatus.CONFLICT,
            "user-deactivated",
            f"{user.username} is deactivated. Reactivate the account first.",
        )
    await db.execute(delete(models.PasswordReset).where(models.PasswordReset.user_id == user.id))
    token, token_hash = new_link_token(services)
    now = services.clock.now()
    reset = models.PasswordReset(
        token_hash=token_hash,
        user_id=user.id,
        created_by_id=auditor.actor.id,
        created_at=now,
        expires_at=now + RESET_LIFETIME,
    )
    db.add(reset)
    auditor.record(models.AuditAction.USER_PASSWORD_RESET_CREATED, of_user(user))
    await db.commit()
    return NewPasswordReset(
        link=public_link(services, "reset-password", "token", token), expires_at=reset.expires_at
    )
