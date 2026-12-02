"""Signing in with GitHub, and linking and unlinking it: browser-only flows.

`start` sends the browser to GitHub to sign in and `callback` takes it back. Both are
page navigations rather than API calls, so they answer with redirects to the SPA and
stay out of the schema. Linking starts with `POST link` instead, an unsafe request a
cross-site page can't make. A problem on the way lands on the SPA page with
`github_error` set to the problem's type.
"""

import logging
from http import HTTPStatus
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from plyforge import audit, models
from plyforge.api.deps import Db, ServicesDep, SignedInUser
from plyforge.api.schemas import GitHubAuthorization, GitHubIdentity
from plyforge.auth import session_user, start_session
from plyforge.github import (
    CALLBACK,
    ROUTES,
    GitHubError,
    Identity,
    OAuthApp,
    Returned,
    StateMismatchError,
    callback_url,
)
from plyforge.github_flow import Flow, end_flow, held_identity, hold_identity, start_flow
from plyforge.models import UserStatus
from plyforge.problems import RESPONSES, Problem
from plyforge.services import Services

logger = logging.getLogger(__name__)

router = APIRouter(prefix=ROUTES, tags=["browser"], responses=RESPONSES)


class _Refused(Exception):
    """The flow ends with the problem of this type, shown on the page it started from."""

    def __init__(self, problem: str) -> None:
        super().__init__(problem)
        self.problem = problem


def _to(path: str, cookies: Response, **params: str) -> RedirectResponse:
    """A redirect to the SPA's `path`, setting the cookies set on `cookies`."""
    query = f"?{urlencode(params)}" if params else ""
    redirect = RedirectResponse(path + query, status_code=HTTPStatus.SEE_OTHER)
    for cookie in cookies.headers.getlist("set-cookie"):
        redirect.headers.append("set-cookie", cookie)
    return redirect


def _back(flow: Flow, cookies: Response, problem: str) -> RedirectResponse:
    """Back to the page the flow started from, with its problem: the Account page when
    linking, and the Invite's page when joining with one."""
    if flow.linking_user_id is not None:
        return _to("/account", cookies, github_error=problem)
    if flow.invite is not None:
        return _to("/register", cookies, invite=flow.invite, github_error=problem)
    return _to("/sign-in", cookies, github_error=problem)


def github_disabled() -> Problem:
    return Problem(
        HTTPStatus.FORBIDDEN, "github-disabled", "This instance doesn't offer GitHub sign-in."
    )


@router.get("/start", include_in_schema=False)
async def start_github_sign_in(
    db: Db, services: ServicesDep, invite: str | None = None
) -> RedirectResponse:
    """Send the browser to GitHub to sign in. If the GitHub account links to no account,
    the browser comes back to register with it, using `invite` if given."""
    cookies = Response()
    app = OAuthApp.of(await db.get_one(models.InstanceSettings, 1))
    if app is None:
        return _to("/sign-in", cookies, github_error="github-disabled")
    sent = services.github.authorize(app, callback_url(services.settings))
    start_flow(cookies, services, sent, invite=invite)
    return _to(sent.url, cookies)


@router.post("/link")
async def link_github(
    user: SignedInUser, response: Response, db: Db, services: ServicesDep
) -> GitHubAuthorization:
    """Start linking a GitHub account to the signed-in account: send the browser to the
    URL returned. GitHub sends it back to finish the link, as long as this account is
    still the one signed in."""
    app = OAuthApp.of(await db.get_one(models.InstanceSettings, 1))
    if app is None:
        raise github_disabled()
    sent = services.github.authorize(app, callback_url(services.settings))
    start_flow(response, services, sent, linking_user_id=user.id)
    return GitHubAuthorization(url=sent.url)


class Callback(BaseModel):
    """What GitHub sends the browser back with: a code and the `state` it was sent, or
    an error such as `access_denied`."""

    code: str | None = None
    state: str | None = None
    error: str | None = None


CallbackQuery = Annotated[Callback, Query()]


@router.get(CALLBACK, include_in_schema=False)
async def finish_github_sign_in(
    request: Request, db: Db, services: ServicesDep, returned: CallbackQuery
) -> RedirectResponse:
    """Where GitHub sends the browser back to, with a code that says who signed in."""
    cookies = Response()
    # The flow ends here whatever happens, so GitHub's state works once.
    flow = end_flow(request, cookies, services)
    if flow is None:
        return _to("/sign-in", cookies, github_error="github-state-invalid")
    try:
        identity = await _identity(flow, returned, db, services)
        if flow.linking_user_id is not None:
            signed_in = await session_user(db, services, request, cookies)
            await _link(flow.linking_user_id, signed_in, identity, db, services)
            return _to("/account", cookies)
        return await _sign_in_or_register(flow, identity, cookies, db, services)
    except _Refused as refused:
        return _back(flow, cookies, refused.problem)


async def _identity(flow: Flow, returned: Callback, db: Db, services: Services) -> Identity:
    """The GitHub account the browser came back from, once Authlib has checked its state
    and exchanged its code."""
    if returned.error is not None or returned.code is None:
        raise _Refused("github-denied")
    if returned.state is None:
        raise _Refused("github-state-invalid")
    app = OAuthApp.of(await db.get_one(models.InstanceSettings, 1))
    if app is None:
        raise _Refused("github-disabled")
    try:
        return await services.github.identity(
            app,
            callback_url(services.settings),
            Returned(
                code=returned.code,
                state=returned.state,
                sent_state=flow.state,
                code_verifier=flow.code_verifier,
            ),
        )
    except StateMismatchError as error:
        raise _Refused("github-state-invalid") from error
    except GitHubError as error:
        logger.warning("GitHub sign-in failed: %s", error)
        raise _Refused("github-failed") from error


async def _link(
    linking_user_id: int,
    signed_in: models.User | None,
    identity: Identity,
    db: Db,
    services: Services,
) -> None:
    """Link the GitHub account to the account that asked, if it is still the one
    `signed_in`."""
    if signed_in is None or signed_in.id != linking_user_id:
        raise _Refused("github-state-invalid")
    # Locked, so two links to one account at once can't both see it unlinked.
    user = await db.get_one(models.User, signed_in.id, with_for_update=True, populate_existing=True)
    linked = await db.scalar(select(models.User.id).where(models.User.github_id == identity.id))
    if linked is not None and linked != user.id:
        raise _Refused("github-linked-elsewhere")
    if user.github_id is not None and user.github_id != identity.id:
        raise _Refused("github-already-linked")
    linking = user.github_id is None
    user.github_id, user.github_login = identity.id, identity.login
    if linking:
        audit.record(
            db,
            services.clock.now(),
            models.AuditAction.USER_GITHUB_LINKED,
            audit.of_user(user),
            actor=user,
            details={"github": identity.login},
        )
    try:
        await db.commit()
    except IntegrityError as error:
        # Another account linked it between the check and the update.
        raise _Refused("github-linked-elsewhere") from error


async def _sign_in_or_register(
    flow: Flow, identity: Identity, cookies: Response, db: Db, services: Services
) -> RedirectResponse:
    """Sign in the account the GitHub account links to, or send the browser to register
    with it if it links to none."""
    linked = await db.scalar(
        select(models.User).where(models.User.github_id == identity.id).with_for_update()
    )
    if linked is None:
        hold_identity(cookies, services, identity)
        params = {"github": "1"} | ({"invite": flow.invite} if flow.invite else {})
        return _to("/register", cookies, **params)
    if linked.status == UserStatus.DEACTIVATED:
        raise _Refused("account-deactivated")
    linked.github_login = identity.login
    await start_session(db, services, linked, cookies)
    await db.commit()
    return _to("/", cookies)


@router.get("/identity")
async def get_github_identity(request: Request, services: ServicesDep) -> GitHubIdentity:
    """The GitHub account this browser just signed in with, which links to no account
    yet, for registering with it."""
    pending = held_identity(request, services)
    if pending is None:
        raise identity_missing()
    return GitHubIdentity(login=pending.login)


def identity_missing() -> Problem:
    return Problem(
        HTTPStatus.BAD_REQUEST,
        "github-identity-missing",
        "Sign in with GitHub again: it has been too long since you did.",
    )


@router.delete("", status_code=HTTPStatus.NO_CONTENT)
async def unlink_github(user: SignedInUser, db: Db, services: ServicesDep) -> None:
    """Unlink the signed-in account's GitHub account, as long as it has a password to
    sign in with. Browser-only, like linking, as no API token may change how an account
    signs in."""
    if user.github_id is None:
        return
    if user.password_hash is None:
        raise Problem(
            HTTPStatus.CONFLICT,
            "last-sign-in-method",
            "GitHub is the only way you sign in. Set a password before you unlink it.",
        )
    audit.record(
        db,
        services.clock.now(),
        models.AuditAction.USER_GITHUB_UNLINKED,
        audit.of_user(user),
        actor=user,
        details={"github": user.github_login},
    )
    user.github_id = user.github_login = None
    await db.commit()
