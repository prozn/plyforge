"""Browser-only flows: first-admin setup, joining, password sign-in, password resets
and signing out.

They are part of the schema so the SPA gets typed calls, but they are not part of
the scriptable API: they exist to set and clear the session cookie, and to show
signed-out visitors what joining offers them.
"""

import hmac
from http import HTTPStatus

from fastapi import APIRouter, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from plyforge import models
from plyforge.accounts import named, usable_invite, usable_reset, username_taken
from plyforge.api.deps import Db, ServicesDep, SignedInUser
from plyforge.api.schemas import (
    InvitePreview,
    PasswordResetRequest,
    RegisterRequest,
    Registration,
    SetupRequest,
    SignInRequest,
    User,
)
from plyforge.auth import end_all_sessions, end_session, start_session
from plyforge.bootstrap import active_admin_exists
from plyforge.models import Role, UserStatus
from plyforge.problems import RESPONSES, Problem
from plyforge.security import hash_password, keyed_hash, verify_password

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
        password_hash=hash_password(body.password),
        role=Role.ADMIN,
        status=UserStatus.ACTIVE,
        created_at=services.clock.now(),
    )
    db.add(user)
    state.setup_token_hash = None
    await db.flush()
    await start_session(db, services, user, response)
    await db.commit()
    return User.model_validate(user)


@router.post("/sign-in")
async def sign_in(body: SignInRequest, response: Response, db: Db, services: ServicesDep) -> User:
    user = await db.scalar(select(models.User).where(named(body.username)))
    if not verify_password(user.password_hash if user else None, body.password) or user is None:
        raise Problem(HTTPStatus.UNAUTHORIZED, "invalid-credentials", "Wrong username or password.")
    if user.status == UserStatus.DEACTIVATED:
        raise Problem(
            HTTPStatus.FORBIDDEN, "account-deactivated", "An admin has deactivated this account."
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
    """Whether people may register without an Invite."""
    settings = await db.get_one(models.InstanceSettings, 1)
    return Registration(open=settings.open_registration)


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
    body: RegisterRequest, response: Response, db: Db, services: ServicesDep
) -> User:
    """Create an account and sign it in. An Invite makes it active with the Invite's
    role; without one, while registration is open, it is a pending account until an
    admin approves it as a member or with another role."""
    invite = None
    if body.invite is not None:
        invite = await usable_invite(db, services, body.invite, lock=True)
        if invite is None:
            raise _invite_invalid()
    elif not (await db.get_one(models.InstanceSettings, 1)).open_registration:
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
        password_hash=hash_password(body.password),
        role=Role.MEMBER if invite is None else invite.role,
        status=UserStatus.PENDING if invite is None else UserStatus.ACTIVE,
        created_at=now,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as error:
        # Someone took the name between the check and the insert.
        raise taken from error
    if invite is not None:
        invite.used_at = now
        invite.used_by_id = user.id
    await start_session(db, services, user, response)
    await db.commit()
    return User.model_validate(user)


@router.post("/password-reset")
async def reset_password(
    body: PasswordResetRequest, response: Response, db: Db, services: ServicesDep
) -> User:
    """Set a new password with an admin's one-time link. Every other session of the
    account ends, and this browser is signed in."""
    reset = await usable_reset(db, services, body.token)
    user = None if reset is None else await db.get(models.User, reset.user_id)
    if reset is None or user is None or user.status == UserStatus.DEACTIVATED:
        raise Problem(
            HTTPStatus.NOT_FOUND,
            "reset-link-invalid",
            "This password-reset link is no longer valid. Ask an admin for a new one.",
        )
    user.password_hash = hash_password(body.password)
    await db.delete(reset)
    await end_all_sessions(db, services, user.id)
    await start_session(db, services, user, response)
    await db.commit()
    return User.model_validate(user)
