"""Browser-only flows: first-admin setup, joining, password sign-in, password resets
and signing out. Signing in with GitHub is in `plyforge.api.github`.

They are part of the schema so the SPA gets typed calls, but they are not part of
the scriptable API: they exist to set and clear the session cookie, and to show
signed-out visitors what joining offers them.
"""

import hmac
from http import HTTPStatus

from fastapi import APIRouter, Request, Response
from pydantic import JsonValue
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from plyforge import audit, models
from plyforge.accounts import lock_account, named, usable_invite, usable_reset, username_taken
from plyforge.api.deps import Db, ServicesDep, SessionAuditor, SignedInUser
from plyforge.api.github import github_disabled, identity_missing
from plyforge.api.schemas import (
    InvitePreview,
    PasswordChange,
    PasswordResetRequest,
    RegisterRequest,
    Registration,
    SetupRequest,
    SignInRequest,
    User,
)
from plyforge.auth import end_all_sessions, end_session, start_session
from plyforge.bootstrap import active_admin_exists
from plyforge.db import violates
from plyforge.github import OAuthApp
from plyforge.github_flow import held_identity, release_identity
from plyforge.models import GITHUB_ID_UNIQUE, Role, UserStatus
from plyforge.problems import RESPONSES, Problem
from plyforge.security import keyed_hash

router = APIRouter(prefix="/auth", tags=["browser"], responses=RESPONSES)


@router.post("/setup", status_code=HTTPStatus.CREATED)
async def complete_setup(
    body: SetupRequest, response: Response, db: Db, services: ServicesDep
) -> User:
    """Create the first admin with the one-time link printed on first start."""
    state = (await db.execute(select(models.InstanceState).with_for_update())).scalar_one()
    if (
        await active_admin_exists(db)
        or state.setup_token_hash is None
        or not hmac.compare_digest(
            state.setup_token_hash, keyed_hash(state.session_secret, body.token)
        )
    ):
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "setup-link-invalid",
            "This setup link is no longer valid. Restart the instance for a new one "
            "if no admin exists yet.",
        )
    user = models.User(
        username=body.username,
        password_hash=await services.passwords.hash(body.password),
        role=Role.ADMIN,
        status=UserStatus.ACTIVE,
        created_at=services.clock.now(),
    )
    db.add(user)
    state.setup_token_hash = None
    await db.flush()
    _audit_registered(db, user, {"via": "setup"})
    await start_session(db, services, user, response)
    await db.commit()
    return User.model_validate(user)


@router.post("/sign-in")
async def sign_in(
    body: SignInRequest, request: Request, response: Response, db: Db, services: ServicesDep
) -> User:
    client_address = request.client.host if request.client else "unknown"
    with services.sign_in_throttle.attempt(client_address, services.clock.now()) as attempt:
        # A shared lock, so a sign-in overlapping a password change checks the new one.
        user = await db.scalar(
            select(models.User).where(named(body.username)).with_for_update(read=True)
        )
        password_hash = user.password_hash if user else None
        if not await services.passwords.verify(password_hash, body.password) or user is None:
            attempt.failed = True
            raise Problem(
                HTTPStatus.UNAUTHORIZED, "invalid-credentials", "Wrong username or password."
            )
        if user.status == UserStatus.DEACTIVATED:
            raise Problem(
                HTTPStatus.FORBIDDEN,
                "account-deactivated",
                "An admin has deactivated this account.",
            )
        await start_session(db, services, user, response)
        await db.commit()
        return User.model_validate(user)


@router.post("/sign-out", status_code=HTTPStatus.NO_CONTENT)
async def sign_out(request: Request, response: Response, db: Db, services: ServicesDep) -> None:
    await end_session(db, services, request, response)
    await db.commit()


@router.post("/sign-out-everywhere", status_code=HTTPStatus.NO_CONTENT)
async def sign_out_everywhere(
    user: SignedInUser, request: Request, response: Response, db: Db, services: ServicesDep
) -> None:
    """End every session of the signed-in account, on every device."""
    await end_all_sessions(db, services, user.id)
    await end_session(db, services, request, response)
    await db.commit()


@router.get("/registration")
async def get_registration(db: Db) -> Registration:
    """Whether people may register without an Invite, and whether they may join and sign
    in with GitHub."""
    settings = await db.get_one(models.InstanceSettings, 1)
    return Registration(open=settings.open_registration, github=OAuthApp.of(settings) is not None)


def _invite_invalid() -> Problem:
    return Problem(
        HTTPStatus.NOT_FOUND,
        "invite-invalid",
        "This Invite is no longer valid: it was used or revoked, or it expired.",
    )


@router.get("/invites/{token}")
async def preview_invite(token: str, db: Db, services: ServicesDep) -> InvitePreview:
    """The role an Invite's link offers, if it is still valid."""
    invite = await usable_invite(db, services, token)
    if invite is None:
        raise _invite_invalid()
    return InvitePreview(role=invite.role, expires_at=invite.expires_at)


@router.post("/register", status_code=HTTPStatus.CREATED)
async def register(
    body: RegisterRequest, request: Request, response: Response, db: Db, services: ServicesDep
) -> User:
    """Create an account and sign it in. An Invite makes it active with the Invite's
    role and datagen permission; without one, while registration is open, it is a
    pending account until an admin approves it as a member or with another role. With
    `github`, the account signs in with the GitHub account this browser just signed in
    with."""
    settings = await db.get_one(models.InstanceSettings, 1)
    github = None
    if body.github:
        if OAuthApp.of(settings) is None:
            raise github_disabled()
        github = held_identity(request, services)
        if github is None:
            raise identity_missing()
        if await db.scalar(select(models.User.id).where(models.User.github_id == github.id)):
            raise _github_linked_elsewhere(github.login)
    invite = None
    if body.invite is not None:
        invite = await usable_invite(db, services, body.invite, lock=True)
        if invite is None:
            raise _invite_invalid()
    elif not settings.open_registration:
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "registration-closed",
            "This instance takes new members by Invite only. Ask an admin for one.",
        )
    taken = Problem(
        HTTPStatus.CONFLICT, "username-taken", f"The username {body.username} is taken."
    )
    if await username_taken(db, body.username):
        raise taken
    now = services.clock.now()
    user = models.User(
        username=body.username,
        password_hash=None
        if body.password is None
        else await services.passwords.hash(body.password),
        github_id=None if github is None else github.id,
        github_login=None if github is None else github.login,
        role=Role.MEMBER if invite is None else invite.role,
        datagen_permission=invite is not None and invite.datagen_permission,
        status=UserStatus.PENDING if invite is None else UserStatus.ACTIVE,
        created_at=now,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as error:
        # Someone took the name, or linked the GitHub account, between the check and the
        # insert.
        if github is not None and violates(error, GITHUB_ID_UNIQUE):
            raise _github_linked_elsewhere(github.login) from error
        raise taken from error
    if invite is not None:
        invite.used_at = now
        invite.used_by_id = user.id
    _audit_registered(
        db, user, {"via": "open"} if invite is None else {"via": "invite", "invite_id": invite.id}
    )
    if github is not None:
        release_identity(response, services)
    await start_session(db, services, user, response)
    await db.commit()
    return User.model_validate(user)


def _audit_registered(db: Db, user: models.User, how: dict[str, JsonValue]) -> None:
    """Log the account's creation, `how` saying whether by the setup link, by an Invite
    (and which) or by open registration."""
    audit.record(
        db,
        user.created_at,
        models.AuditAction.USER_REGISTERED,
        audit.of_user(user),
        actor=user,
        details={
            **how,
            "role": user.role,
            "datagen_permission": user.datagen_permission,
            "github": user.github_id is not None,
        },
    )


def _github_linked_elsewhere(login: str) -> Problem:
    return Problem(
        HTTPStatus.CONFLICT,
        "github-linked-elsewhere",
        f"The GitHub account {login} is linked to another account. Sign in with it instead.",
    )


@router.post("/password-reset")
async def reset_password(
    body: PasswordResetRequest, response: Response, db: Db, services: ServicesDep
) -> User:
    """Set a new password with an admin's one-time link. Every other session of the
    account ends, and this browser is signed in."""
    found = await usable_reset(db, services, body.token)
    user = None if found is None else await db.get(models.User, found.user_id)
    if user is not None:
        await lock_account(db, user)
    # Under the account's lock, the link is still there unless a change used it up.
    reset = None if user is None else await usable_reset(db, services, body.token, lock=True)
    if reset is None or user is None or user.status == UserStatus.DEACTIVATED:
        raise Problem(
            HTTPStatus.NOT_FOUND,
            "reset-link-invalid",
            "This password-reset link is no longer valid. Ask an admin for a new one.",
        )
    audit.record(
        db,
        services.clock.now(),
        models.AuditAction.USER_PASSWORD_RESET_USED,
        audit.of_user(user),
        actor=user,
    )
    return await _set_password(db, services, user, body.password, response)


@router.post("/password")
async def change_password(
    body: PasswordChange,
    auditor: SessionAuditor,
    response: Response,
    db: Db,
    services: ServicesDep,
) -> User:
    """Change the signed-in account's password, given its current one. Any password-reset
    link an admin made for it stops working, every session of the account ends, and this
    browser is signed in afresh."""
    user = auditor.actor
    # A change, a reset or deactivation that went first leaves this one checking what it
    # committed.
    await lock_account(db, user)
    if user.status != UserStatus.ACTIVE:
        raise Problem(
            HTTPStatus.FORBIDDEN, "account-deactivated", "An admin has deactivated this account."
        )
    if user.password_hash is None:
        raise Problem(
            HTTPStatus.CONFLICT,
            "password-not-set",
            "This account has no password to change. Ask an admin for a password-reset "
            "link to set one.",
        )
    if not await services.passwords.verify(user.password_hash, body.current_password):
        raise Problem(
            HTTPStatus.FORBIDDEN, "current-password-wrong", "Your current password is wrong."
        )
    if body.new_password == body.current_password:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "password-unchanged",
            "Choose a new password that differs from your current one.",
        )
    auditor.record(models.AuditAction.USER_PASSWORD_CHANGED, audit.of_user(user))
    return await _set_password(db, services, user, body.new_password, response)


async def _set_password(
    db: Db, services: ServicesDep, user: models.User, password: str, response: Response
) -> User:
    """Give the account a new password and commit. Its password-reset links stop working,
    every session of the account ends, and this browser is signed in afresh."""
    user.password_hash = await services.passwords.hash(password)
    await db.execute(delete(models.PasswordReset).where(models.PasswordReset.user_id == user.id))
    await end_all_sessions(db, services, user.id)
    await start_session(db, services, user, response)
    await db.commit()
    return User.model_validate(user)
