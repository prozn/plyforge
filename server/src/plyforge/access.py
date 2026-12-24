"""Checking and taking back access with the instance stopped, as after restoring a
backup from an earlier point in time: the `plyforge access` commands.

Restoring an older backup brings back its accounts, roles, sessions, tokens and links as
they were then, so changes made since, such as a deactivation or a revoked token, are
undone. These commands let an admin see that state and take access back before anyone
can use the instance. Each change is recorded in the audit log as the instance's.

They run while the instance is stopped, so no event stream is open to end, and the
next start reads a replaced session secret.
"""

from dataclasses import dataclass
from datetime import UTC
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import aliased

from plyforge import audit
from plyforge.accounts import lock_active_admins, named, take_access_away
from plyforge.backups import head_revision, schema_revision
from plyforge.models import (
    ApiToken,
    AuditAction,
    AuditEntry,
    InstanceState,
    Invite,
    PasswordReset,
    Session,
    User,
    UserStatus,
    WorkerToken,
)
from plyforge.security import new_secret


class Refused(RuntimeError):
    """The command can't do what it was asked. Nothing was changed."""


if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class RevokedTokens:
    api_tokens: int
    worker_tokens: int


@dataclass(frozen=True)
class RevokedLinks:
    invites: int
    password_resets: int


@dataclass(frozen=True)
class Replaced:
    """What replacing the session secret ended, since nothing it vouched for works."""

    sessions: int
    tokens: RevokedTokens
    links: RevokedLinks


def check_schema(url: str) -> None:
    """Refuse a database at another schema than this code's, as one is after a dump from
    before an upgrade is loaded: run the release that matches it. Blocking."""
    revision, head = schema_revision(url), head_revision(url)
    if revision != head:
        raise Refused(
            f"The database is at schema revision {revision}, but this version of Plyforge "
            f"expects {head}. Run the release that matches it."
        )


async def report(db: AsyncSession) -> str:
    """Who can get in, and how, as the database holds it now: accounts with their roles,
    statuses, sign-in methods and sessions, then the tokens and links that work. Sorted,
    and free of the time it runs, so two reports diff cleanly."""
    latest = await db.scalar(select(func.max(AuditEntry.at)))
    state = await db.get(InstanceState, 1)
    setup = state is not None and state.setup_token_hash is not None
    sessions = dict(
        (await db.execute(select(Session.user_id, func.count()).group_by(Session.user_id))).all()
    )
    users = await db.scalars(select(User).order_by(func.lower(User.username)))
    accounts = [_account(user, sessions.get(user.id, 0)) for user in users]
    api_tokens = await _live_tokens(db, ApiToken)
    worker_tokens = await _live_tokens(db, WorkerToken)
    owner = aliased(User)
    invites = await db.execute(
        select(Invite, owner.username)
        .join(owner, owner.id == Invite.created_by_id)
        .where(Invite.used_at.is_(None))
        .order_by(Invite.id)
    )
    resetter = aliased(User)
    resets = await db.execute(
        select(PasswordReset, owner.username, resetter.username)
        .join(owner, owner.id == PasswordReset.user_id)
        .join(resetter, resetter.id == PasswordReset.created_by_id)
        .order_by(PasswordReset.id)
    )
    sections = {
        "Accounts": accounts,
        "API tokens not revoked": [
            f'{name} "{token.label}": {token.scope}, expires {_time(token.expires_at)}, '
            f"made {_time(token.created_at)}"
            for token, name in api_tokens
        ],
        "Worker tokens not revoked": [
            f'{name} "{token.label}": made {_time(token.created_at)}'
            for token, name in worker_tokens
        ],
        "Unused Invites": [
            f"{_role(invite)}, by {name}, expires {_time(invite.expires_at)}"
            for invite, name in invites.tuples()
        ],
        "Password-reset links": [
            f"{name}, by {by}, expires {_time(reset.expires_at)}"
            for reset, name, by in resets.tuples()
        ],
    }
    lines = [
        f"Latest audit entry: {_time(latest, never='none')}",
        f"First-admin setup link: {'waiting to be used' if setup else 'none'}",
    ]
    for title, items in sections.items():
        lines += ["", title, *(f"  {item}" for item in items or ["none"])]
    return "\n".join(lines)


async def _live_tokens[T: (ApiToken, WorkerToken)](
    db: AsyncSession, model: type[T]
) -> list[tuple[T, str]]:
    """The tokens of a kind that aren't revoked, with their owners' usernames, by owner."""
    owner = aliased(User)
    rows = await db.execute(
        select(model, owner.username)
        .join(owner, owner.id == model.user_id)
        .where(model.revoked_at.is_(None))
        .order_by(func.lower(owner.username), model.id)
    )
    return list(rows.tuples())


def _account(user: User, sessions: int) -> str:
    methods = [
        *(["password"] if user.password_hash is not None else []),
        *([f"GitHub {user.github_login}"] if user.github_id is not None else []),
    ]
    sign_in = " and ".join(methods) or "no sign-in method"
    plural = "" if sessions == 1 else "s"
    return f"{user.username}: {_role(user)}, {user.status}, {sign_in}, {sessions} session{plural}"


def _role(granted: User | Invite) -> str:
    """The role, and the datagen permission if an admin granted it."""
    permission = " with the datagen permission" if granted.datagen_permission else ""
    return f"{granted.role}{permission}"


def _time(at: datetime | None, never: str = "never") -> str:
    return never if at is None else at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


async def sign_out_everyone(db: AsyncSession, now: datetime) -> int:
    """End every session; returns how many there were. Accounts sign in again as usual."""
    ended = await _end_sessions(db, now)
    await db.commit()
    return ended


async def revoke_all_tokens(db: AsyncSession, now: datetime) -> RevokedTokens:
    """Revoke every API token and worker token. Members make new ones, and give their
    workers the new worker tokens."""
    revoked = await _revoke_tokens(db, now)
    await db.commit()
    return revoked


async def revoke_links(db: AsyncSession, now: datetime) -> RevokedLinks:
    """Stop every unused Invite and password-reset link, expired or not. Admins make new
    ones for whoever still needs them."""
    revoked = await _revoke_links(db, now)
    await db.commit()
    return revoked


async def replace_secret(db: AsyncSession, now: datetime) -> Replaced:
    """Give the instance a new session secret, for when a copy of the old one may be in
    the wrong hands, as when a backup was exposed. Sessions, tokens and links are kept as
    keyed hashes with it, and GitHub sign-in's cookies are signed with it, so none of
    them work afterwards: they are ended and revoked so the instance's pages
    say so. A pending first-admin setup link stops working too; the next start prints a
    new one. Passwords still sign in."""
    state = await db.get_one(InstanceState, 1, with_for_update=True)
    state.session_secret = new_secret()
    state.setup_token_hash = None
    audit.record(db, now, AuditAction.INSTANCE_SECRET_REPLACED, audit.INSTANCE)
    replaced = Replaced(
        sessions=await _end_sessions(db, now),
        tokens=await _revoke_tokens(db, now),
        links=await _revoke_links(db, now),
    )
    await db.commit()
    return replaced


async def _end_sessions(db: AsyncSession, now: datetime) -> int:
    ended = len((await db.scalars(delete(Session).returning(Session.id))).all())
    audit.record(
        db, now, AuditAction.INSTANCE_SESSIONS_ENDED, audit.INSTANCE, details={"sessions": ended}
    )
    return ended


async def _revoke_tokens(db: AsyncSession, now: datetime) -> RevokedTokens:
    api = await db.scalars(
        update(ApiToken)
        .where(ApiToken.revoked_at.is_(None))
        .values(revoked_at=now)
        .returning(ApiToken.id)
    )
    worker = await db.scalars(
        update(WorkerToken)
        .where(WorkerToken.revoked_at.is_(None))
        .values(revoked_at=now)
        .returning(WorkerToken.id)
    )
    revoked = RevokedTokens(api_tokens=len(api.all()), worker_tokens=len(worker.all()))
    audit.record(
        db,
        now,
        AuditAction.INSTANCE_TOKENS_REVOKED,
        audit.INSTANCE,
        details={"api_tokens": revoked.api_tokens, "worker_tokens": revoked.worker_tokens},
    )
    return revoked


async def _revoke_links(db: AsyncSession, now: datetime) -> RevokedLinks:
    invites = await db.scalars(delete(Invite).where(Invite.used_at.is_(None)).returning(Invite.id))
    resets = await db.scalars(delete(PasswordReset).returning(PasswordReset.id))
    revoked = RevokedLinks(invites=len(invites.all()), password_resets=len(resets.all()))
    audit.record(
        db,
        now,
        AuditAction.INSTANCE_LINKS_REVOKED,
        audit.INSTANCE,
        details={"invites": revoked.invites, "password_resets": revoked.password_resets},
    )
    return revoked


async def deactivate(db: AsyncSession, now: datetime, usernames: list[str]) -> list[str]:
    """Deactivate the accounts called `usernames`, in any case, as an admin does: their
    sessions end and their tokens are revoked. Refuses, changing nothing, when one isn't
    there or none of the active admins would be left. Returns the usernames of those it
    deactivated; one deactivated already is left as it is."""
    admins = await lock_active_admins(db)
    users = list(
        await db.scalars(
            select(User).where(or_(*(named(name) for name in usernames))).with_for_update()
        )
    )
    found = {user.username.lower() for user in users}
    if missing := [name for name in usernames if name.lower() not in found]:
        raise Refused(f"There is no account called {', '.join(missing)}.")
    if admins and set(admins) <= {user.id for user in users}:
        raise Refused("That would leave the instance with no active admin.")
    changed = []
    for user in sorted(users, key=lambda u: u.id):
        if user.status == UserStatus.DEACTIVATED:
            continue
        await take_access_away(db, user, now)
        audit.record(db, now, AuditAction.USER_DEACTIVATED, audit.of_user(user))
        changed.append(user.username)
    await db.commit()
    return changed
