"""The browser's side of signing in with GitHub, kept in two short-lived sealed cookies:
the OAuth state of a sign-in under way, and the GitHub identity of someone who signed
in with an account nothing links yet, until they register with it."""

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from pydantic import BaseModel, ValidationError

from plyforge.security import keyed_hash, seal, unseal

if TYPE_CHECKING:
    from fastapi import Request, Response

    from plyforge.github import Identity
    from plyforge.services import Services

# How long someone has to get through GitHub's page, and then to register.
LIFETIME = timedelta(minutes=10)
FLOW_COOKIE = "plyforge_github_flow"
FLOW_PATH = "/auth/github"
IDENTITY_COOKIE = "plyforge_github_identity"
IDENTITY_PATH = "/auth"


class Flow(BaseModel):
    """A sign-in under way at GitHub."""

    # The OAuth `state` sent to GitHub, which must come back with the browser.
    state: str
    # Link the GitHub account to the signed-in account rather than sign in with it.
    link: bool
    # The Invite to register with, if the GitHub account links to no account.
    invite: str | None
    expires_at: datetime


class PendingIdentity(BaseModel):
    """A GitHub account that signed in in this browser and links to no account."""

    id: int
    login: str
    expires_at: datetime


def _key(services: Services) -> bytes:
    """The key the cookies are sealed with, kept apart from the session secret's other
    uses."""
    return keyed_hash(services.session_secret, "github sign-in cookies")


def _set(response: Response, services: Services, name: str, path: str, model: BaseModel) -> None:
    response.set_cookie(
        name,
        seal(_key(services), model.model_dump_json().encode()),
        max_age=int(LIFETIME.total_seconds()),
        path=path,
        httponly=True,
        samesite="lax",
        secure=services.settings.https,
    )


def _get[M: (Flow, PendingIdentity)](
    request: Request, services: Services, name: str, model: type[M]
) -> M | None:
    value = request.cookies.get(name)
    payload = None if value is None else unseal(_key(services), value)
    if payload is None:
        return None
    try:
        found = model.model_validate_json(payload)
    except ValidationError:
        return None
    return found if found.expires_at > services.clock.now() else None


def _clear(response: Response, services: Services, name: str, path: str) -> None:
    response.delete_cookie(
        name, path=path, httponly=True, samesite="lax", secure=services.settings.https
    )


def start_flow(
    response: Response, services: Services, state: str, *, link: bool, invite: str | None
) -> None:
    flow = Flow(state=state, link=link, invite=invite, expires_at=services.clock.now() + LIFETIME)
    _set(response, services, FLOW_COOKIE, FLOW_PATH, flow)


def end_flow(request: Request, response: Response, services: Services) -> Flow | None:
    """The sign-in this browser started, if it hasn't expired. It can be ended once."""
    _clear(response, services, FLOW_COOKIE, FLOW_PATH)
    return _get(request, services, FLOW_COOKIE, Flow)


def hold_identity(response: Response, services: Services, identity: Identity) -> None:
    pending = PendingIdentity(
        id=identity.id, login=identity.login, expires_at=services.clock.now() + LIFETIME
    )
    _set(response, services, IDENTITY_COOKIE, IDENTITY_PATH, pending)


def held_identity(request: Request, services: Services) -> PendingIdentity | None:
    return _get(request, services, IDENTITY_COOKIE, PendingIdentity)


def release_identity(response: Response, services: Services) -> None:
    _clear(response, services, IDENTITY_COOKIE, IDENTITY_PATH)
