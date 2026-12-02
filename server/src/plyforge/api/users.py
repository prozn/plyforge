"""Accounts: listing them, and an admin's approvals, role changes, deactivations and
password-reset links."""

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
from plyforge.api.deps import AdminUser, CurrentUser, Db, ServicesDep
from plyforge.api.schemas import NewPasswordReset, User, UserFiltersQuery, UserPage, UserUpdate
from plyforge.permissions import has_role
from plyforge.problems import RESPONSES, Problem

router = APIRouter(prefix="/api/v1/users", tags=["users"], responses=RESPONSES)


@router.get("")
async def list_users(user: CurrentUser, db: Db, filters: UserFiltersQuery) -> UserPage:
    conditions = []
    if filters.status:
        conditions.append(models.User.status.in_(filters.status))
    if not has_role(user, models.Role.ADMIN):
        conditions.append(models.User.status != models.UserStatus.PENDING)
    total = await db.scalar(select(func.count()).select_from(models.User).where(*conditions))
    users = await db.scalars(
        select(models.User)
        .where(*conditions)
        .order_by(func.lower(models.User.username))
        .limit(filters.limit)
        .offset(filters.offset)
    )
    return UserPage(
        items=[User.model_validate(u) for u in users],
        total=total or 0,
        limit=filters.limit,
        offset=filters.offset,
    )


async def _find_user(db: Db, username: str) -> models.User:
    user = await db.scalar(select(models.User).where(named(username)).with_for_update())
    if user is None:
        raise Problem(HTTPStatus.NOT_FOUND, "user-not-found", f"There is no account {username}.")
    return user


@router.patch("/{username}")
async def update_user(
    username: str, body: UserUpdate, _: AdminUser, db: Db, services: ServicesDep
) -> User:
    """Change an account's role, approve it, deactivate it or reactivate it. Admins only;
    the instance always keeps at least one active admin."""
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
    if body.role is not None:
        user.role = body.role
    if body.status == models.UserStatus.ACTIVE:
        user.status = models.UserStatus.ACTIVE
    elif body.status == models.UserStatus.DEACTIVATED and user.status != body.status:
        await deactivate(db, user, services.clock.now())
    await db.commit()
    return User.model_validate(user)


@router.delete("/{username}", status_code=HTTPStatus.NO_CONTENT)
async def reject_user(username: str, _: AdminUser, db: Db) -> None:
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
    await db.delete(user)
    await db.commit()


@router.post("/{username}/password-reset", status_code=HTTPStatus.CREATED)
async def create_password_reset(
    username: str, admin: AdminUser, db: Db, services: ServicesDep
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
        created_by_id=admin.id,
        created_at=now,
        expires_at=now + RESET_LIFETIME,
    )
    db.add(reset)
    await db.commit()
    return NewPasswordReset(
        link=public_link(services, "reset-password", "token", token), expires_at=reset.expires_at
    )
