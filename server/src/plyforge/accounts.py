"""Joining and leaving: Invites, password resets, and the rule that an instance always
keeps an active admin."""

from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, func, select, update

from plyforge.auth import delete_sessions
from plyforge.models import ApiToken, Invite, PasswordReset, Role, User, UserStatus, WorkerToken
from plyforge.security import keyed_hash, new_token

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.services import Services

# How long a password-reset link works. An admin passes it on by hand.
RESET_LIFETIME = timedelta(days=1)


def public_link(services: Services, path: str, param: str, token: str) -> str:
    """A link to one of the SPA's pages at the instance's public URL."""
    return f"{services.settings.public_url}/{path}?{param}={token}"


def token_hash(services: Services, token: str) -> bytes:
    return keyed_hash(services.session_secret, token)


def new_link_token(services: Services) -> tuple[str, bytes]:
    """A one-time token for a link, and the keyed hash the database keeps of it."""
    token = new_token()
    return token, token_hash(services, token)


async def usable_invite(
    db: AsyncSession, services: Services, token: str, *, lock: bool = False
) -> Invite | None:
    """The Invite the token names, if nobody has used it and it hasn't expired."""
    query = select(Invite).where(
        Invite.token_hash == token_hash(services, token),
        Invite.used_at.is_(None),
        Invite.expires_at > services.clock.now(),
    )
    if lock:
        query = query.with_for_update()
    return await db.scalar(query)


async def usable_reset(
    db: AsyncSession, services: Services, token: str, *, lock: bool = False
) -> PasswordReset | None:
    """The password reset the token names, if it hasn't expired."""
    query = select(PasswordReset).where(
        PasswordReset.token_hash == token_hash(services, token),
        PasswordReset.expires_at > services.clock.now(),
    )
    if lock:
        query = query.with_for_update()
    return await db.scalar(query)


async def lock_account(db: AsyncSession, user: User) -> None:
    """Lock the account's row and reload it. Whatever sets its password, makes or uses
    its reset links, or deactivates it takes this lock before any reset link's, so they
    queue up instead of deadlocking, and each checks what the one before committed."""
    await db.refresh(user, with_for_update=True)


def named(username: str) -> ColumnElement[bool]:
    """Matches the account called `username`, in any case, as usernames are unique."""
    return func.lower(User.username) == username.lower()


async def username_taken(db: AsyncSession, username: str) -> bool:
    return await db.scalar(select(User.id).where(named(username))) is not None


async def lock_active_admins(db: AsyncSession) -> list[int]:
    """The IDs of the active admins, with their rows locked in ID order. Take this lock
    before any account's own, so two admins changing each other at once queue up instead
    of deadlocking, and neither can leave the instance without an admin."""
    admins = await db.scalars(
        select(User.id)
        .where(User.role == Role.ADMIN, User.status == UserStatus.ACTIVE)
        .order_by(User.id)
        .with_for_update()
    )
    return list(admins.all())


async def deactivate(db: AsyncSession, services: Services, user: User) -> None:
    """End the account's sessions and revoke its worker and API tokens, ending the event
    streams they have open. Its tests carry on."""
    for key in await take_access_away(db, user, services.clock.now()):
        services.events.end_streams_of(key)


async def take_access_away(db: AsyncSession, user: User, now: datetime) -> list[bytes]:
    """Deactivate the account: end its sessions and revoke its worker and API tokens.
    Returns the keys of the sessions and API tokens, whose event streams a running
    instance ends."""
    user.status = UserStatus.DEACTIVATED
    ended = await delete_sessions(db, user.id)
    await db.execute(
        update(WorkerToken)
        .where(WorkerToken.user_id == user.id, WorkerToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    revoked = await db.scalars(
        update(ApiToken)
        .where(ApiToken.user_id == user.id, ApiToken.revoked_at.is_(None))
        .values(revoked_at=now)
        .returning(ApiToken.token_hash)
    )
    return [*ended, *revoked.all()]
