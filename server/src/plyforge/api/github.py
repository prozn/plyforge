"""Signing in with GitHub, and linking and unlinking it: browser-only flows.

`start` sends the browser to GitHub and `callback` takes it back. Both are page
navigations rather than API calls, so they answer with redirects to the SPA and stay
out of the schema. A problem on the way lands on the SPA page with `github_error` set
to the problem's type.
"""

import hmac
import logging
from http import HTTPStatus
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from plyforge import models
from plyforge.api.deps import Db, ServicesDep, SignedInUser
from plyforge.api.schemas import GitHubIdentity
from plyforge.auth import session_user, start_session
from plyforge.github import GitHubError, OAuthApp, callback_url
from plyforge.github_flow import end_flow, held_identity, hold_identity, start_flow
from plyforge.models import UserStatus
from plyforge.problems import RESPONSES, Problem
from plyforge.security import new_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/github", tags=["browser"], responses=RESPONSES)


def _back(*, link: bool) -> str:
    """The SPA page a GitHub problem lands on: the Account page when linking."""
    return "/account" if link else "/sign-in"


def _to(path: str, cookies: Response, **params: str) -> RedirectResponse:
    """A redirect to the SPA's `path`, setting the cookies set on `cookies`."""
    query = f"?{urlencode(params)}" if params else ""
    redirect = RedirectResponse(path + query, status_code=HTTPStatus.SEE_OTHER)
    for cookie in cookies.headers.getlist("set-cookie"):
        redirect.headers.append("set-cookie", cookie)
    return redirect


@router.get("/start", include_in_schema=False)
async def start_github_sign_in(
    request: Request,
    db: Db,
    services: ServicesDep,
    *,
    invite: str | None = None,
    link: bool = False,
) -> RedirectResponse:
    """Send the browser to GitHub to sign in, or, with `link`, to link the GitHub account
    to the signed-in account. If the GitHub account links to no account, the browser
    comes back to register with it, using `invite` if given."""
    cookies = Response()
    app = OAuthApp.of(await db.get_one(models.InstanceSettings, 1))
    if app is None:
        return _to(_back(link=link), cookies, github_error="github-disabled")
    if link and await session_user(db, services, request, cookies) is None:
        return _to("/sign-in", cookies, redirect="/account")
    state = new_token()
    start_flow(cookies, services, state, link=link, invite=None if link else invite)
    authorize = services.github.authorize_url(app, callback_url(services.settings), state)
    return _to(authorize, cookies)


class Callback(BaseModel):
    """What GitHub sends the browser back with: a code, or an error such as
    `access_denied`, and the `state` it was sent."""

    code: str | None = None
    state: str | None = None
    error: str | None = None


CallbackQuery = Annotated[Callback, Query()]


def _same_state(sent: str, returned: str | None) -> bool:
    return returned is not None and hmac.compare_digest(sent.encode(), returned.encode())


@router.get("/callback", include_in_schema=False)
async def finish_github_sign_in(  # noqa: PLR0911  # one return per outcome of the flow
    request: Request, db: Db, services: ServicesDep, returned: CallbackQuery
) -> RedirectResponse:
    """Where GitHub sends the browser back to, with a code that says who signed in."""
    cookies = Response()
    # The flow ends here whatever happens, so GitHub's state works once.
    flow = end_flow(request, cookies, services)
    if flow is None or not _same_state(flow.state, returned.state):
        return _to("/sign-in", cookies, github_error="github-state-invalid")
    back = _back(link=flow.link)
    code = returned.code
    if returned.error is not None or code is None:
        return _to(back, cookies, github_error="github-denied")
    app = OAuthApp.of(await db.get_one(models.InstanceSettings, 1))
    if app is None:
        return _to(back, cookies, github_error="github-disabled")
    try:
        identity = await services.github.identity(app, code, callback_url(services.settings))
    except GitHubError as failure:
        logger.warning("GitHub sign-in failed: %s", failure)
        return _to(back, cookies, github_error="github-failed")
    linked = await db.scalar(
        select(models.User).where(models.User.github_id == identity.id).with_for_update()
    )

    if flow.link:
        user = await session_user(db, services, request, cookies)
        if user is None:
            return _to("/sign-in", cookies, redirect="/account")
        if linked is not None and linked.id != user.id:
            return _to(back, cookies, github_error="github-linked-elsewhere")
        if user.github_id is not None and user.github_id != identity.id:
            return _to(back, cookies, github_error="github-already-linked")
        user.github_id, user.github_login = identity.id, identity.login
        try:
            await db.commit()
        except IntegrityError:
            # Another account linked it between the check and the update.
            return _to(back, cookies, github_error="github-linked-elsewhere")
        return _to("/account", cookies)

    if linked is None:
        hold_identity(cookies, services, identity)
        params = {"github": "1"} | ({"invite": flow.invite} if flow.invite else {})
        return _to("/register", cookies, **params)
    if linked.status == UserStatus.DEACTIVATED:
        return _to(back, cookies, github_error="account-deactivated")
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
async def unlink_github(user: SignedInUser, db: Db) -> None:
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
    user.github_id = user.github_login = None
    await db.commit()
