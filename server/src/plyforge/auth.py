"""Browser sessions: the cookie, its lifetime and who it signs in."""

from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy import delete, select

from plyforge.models import Session, User, UserStatus
from plyforge.security import keyed_hash, new_token

if TYPE_CHECKING:
    from fastapi import Request, Response
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.services import Services

COOKIE = "plyforge_session"
LIFETIME = timedelta(days=30)
# Renew a session on use once this much of its lifetime has passed.
RENEW_AFTER = timedelta(days=1)


def _set_cookie(response: Response, services: Services, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(LIFETIME.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=services.settings.https,
        path="/",
    )


async def start_session(
    db: AsyncSession, services: Services, user: User, response: Response
) -> None:
    token = new_token()
    now = services.clock.now()
    db.add(
        Session(
            token_hash=keyed_hash(services.session_secret, token),
            user_id=user.id,
            created_at=now,
            expires_at=now + LIFETIME,
        )
    )
    _set_cookie(response, services, token)


def session_key(services: Services, request: Request) -> bytes | None:
    """What the database stores for the request's session cookie, if it has one."""
    token = request.cookies.get(COOKIE)
    return None if token is None else keyed_hash(services.session_secret, token)


async def end_session(
    db: AsyncSession, services: Services, request: Request, response: Response
) -> None:
    """Sign this browser out, ending the event streams it has open."""
    if key := session_key(services, request):
        await db.execute(delete(Session).where(Session.token_hash == key))
        services.events.end_streams_of(key)
    response.delete_cookie(COOKIE, httponly=True, samesite="lax", secure=services.settings.https)


async def end_all_sessions(db: AsyncSession, services: Services, user_id: int) -> None:
    """Sign the account out everywhere, as resetting its password does, ending every
    event stream it has open."""
    for key in await delete_sessions(db, user_id):
        services.events.end_streams_of(key)


async def delete_sessions(db: AsyncSession, user_id: int) -> list[bytes]:
    """Delete the account's sessions; returns their keys, whose event streams a running
    instance ends."""
    ended = await db.scalars(
        delete(Session).where(Session.user_id == user_id).returning(Session.token_hash)
    )
    return list(ended.all())


async def session_user(
    db: AsyncSession, services: Services, request: Request, response: Response
) -> User | None:
    """The account the session cookie signs in, renewing the session on use. It may be
    pending approval; a deactivated account has no sessions."""
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    now = services.clock.now()
    row = (
        await db.execute(
            select(Session, User)
            .join(User, User.id == Session.user_id)
            .where(Session.token_hash == keyed_hash(services.session_secret, token))
        )
    ).one_or_none()
    if row is None:
        return None
    session, user = row
    if session.expires_at <= now or user.status == UserStatus.DEACTIVATED:
        await db.delete(session)
        await db.commit()
        return None
    if session.expires_at - now < LIFETIME - RENEW_AFTER:
        session.expires_at = now + LIFETIME
        await db.commit()
        _set_cookie(response, services, token)
    return user
