"""Browser-only flows: first-admin setup, password sign-in and sign-out.

They are part of the schema so the SPA gets typed calls, but they are not part of
the scriptable API: they exist to set and clear the session cookie.
"""

import hmac
from http import HTTPStatus

from fastapi import APIRouter, Request, Response
from sqlalchemy import exists, func, select

from plyforge import models
from plyforge.api.deps import Db, ServicesDep
from plyforge.api.schemas import SetupRequest, SignInRequest, User
from plyforge.auth import end_session, start_session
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
    has_admin = await db.scalar(select(exists().where(models.User.role == Role.ADMIN)))
    if (
        has_admin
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
    user = await db.scalar(
        select(models.User).where(func.lower(models.User.username) == body.username.lower())
    )
    if (
        not verify_password(user.password_hash if user else None, body.password)
        or user is None
        or user.status != UserStatus.ACTIVE
    ):
        raise Problem(HTTPStatus.UNAUTHORIZED, "invalid-credentials", "Wrong username or password.")
    await start_session(db, services, user, response)
    await db.commit()
    return User.model_validate(user)


@router.post("/sign-out", status_code=HTTPStatus.NO_CONTENT)
async def sign_out(request: Request, response: Response, db: Db, services: ServicesDep) -> None:
    await end_session(db, services, request, response)
    await db.commit()
