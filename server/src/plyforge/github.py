"""GitHub's OAuth web application flow, through Authlib's OAuth 2.0 client.

Authlib builds the authorize URL with its `state` and PKCE challenge, checks the `state`
GitHub sends back, and exchanges the code for a token. This module only names GitHub's
endpoints and reads who signed in.

https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps
"""

from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import httpx2
from authlib.common.errors import AuthlibBaseError
from authlib.common.security import generate_token
from authlib.integrations.httpx_client import AsyncOAuth2Client
from authlib.oauth2.rfc6749.errors import MismatchingStateException
from pydantic import BaseModel, ValidationError

if TYPE_CHECKING:
    from plyforge.models import InstanceSettings
    from plyforge.settings import Settings

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
EXCHANGE_URL = "https://github.com/login/oauth/access_token"
USER_URL = "https://api.github.com/user"
TIMEOUT_SECONDS = 10.0
# The browser flow's routes, and the one GitHub sends the browser back to, under the
# instance's public URL. The flow's cookie is scoped to ROUTES.
ROUTES = "/auth/github"
CALLBACK = "/callback"
# RFC 7636 allows 43 to 128 characters.
CODE_VERIFIER_LENGTH = 64


def callback_url(settings: Settings) -> str:
    return settings.public_url + ROUTES + CALLBACK


class GitHubError(Exception):
    """GitHub didn't say who signed in: the code was bad, or GitHub couldn't be reached."""


class StateMismatchError(GitHubError):
    """The browser came back with a `state` other than the one its sign-in sent."""


@dataclass(frozen=True)
class OAuthApp:
    """The instance's OAuth app at GitHub."""

    client_id: str
    client_secret: str

    @classmethod
    def of(cls, settings: InstanceSettings) -> OAuthApp | None:
        """The app, if an admin has turned GitHub sign-in on."""
        if not settings.github_sign_in or not (
            settings.github_client_id and settings.github_client_secret
        ):
            return None
        return cls(settings.github_client_id, settings.github_client_secret)


@dataclass(frozen=True)
class Authorization:
    """Where to send the browser, and what the browser must keep until it comes back."""

    url: str
    state: str
    code_verifier: str


@dataclass(frozen=True)
class Returned:
    """What GitHub sent the browser back with, beside what the browser kept from when it
    was sent: Authlib checks one against the other."""

    code: str
    state: str
    sent_state: str
    code_verifier: str


class Identity(BaseModel):
    """A GitHub account. Its ID never changes; its login can."""

    id: int
    login: str


class GitHub:
    """Talks to GitHub over `transport`, which tests replace with a fake GitHub."""

    def __init__(self, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    def _client(self, app: OAuthApp, redirect_uri: str) -> AsyncOAuth2Client:
        return AsyncOAuth2Client(
            client_id=app.client_id,
            client_secret=app.client_secret,
            # GitHub documents the client's credentials in the form body.
            token_endpoint_auth_method="client_secret_post",  # noqa: S106  # a method name
            redirect_uri=redirect_uri,
            code_challenge_method="S256",
            transport=self._transport,
            timeout=TIMEOUT_SECONDS,
        )

    def authorize(self, app: OAuthApp, redirect_uri: str) -> Authorization:
        """GitHub's page asking the person to let the app read their public profile."""
        code_verifier = generate_token(CODE_VERIFIER_LENGTH)
        client = self._client(app, redirect_uri)
        url, state = client.create_authorization_url(AUTHORIZE_URL, code_verifier=code_verifier)
        return Authorization(url=url, state=state, code_verifier=code_verifier)

    async def token_scopes(self, token: str) -> frozenset[str] | None:
        """The OAuth scopes of a classic token or OAuth token, which GitHub lists in
        `X-OAuth-Scopes`; None if GitHub doesn't list any, as for a fine-grained token,
        or can't be asked."""
        try:
            async with httpx2.AsyncClient(
                transport=self._transport, timeout=TIMEOUT_SECONDS
            ) as client:
                response = await client.get(
                    USER_URL,
                    headers={
                        "Accept": "application/vnd.github+json",
                        "Authorization": f"Bearer {token}",
                    },
                )
        except httpx2.HTTPError:
            return None
        listed = response.headers.get("x-oauth-scopes")
        if response.status_code != HTTPStatus.OK or listed is None:
            return None
        return frozenset(scope.strip() for scope in listed.split(",") if scope.strip())

    async def identity(self, app: OAuthApp, redirect_uri: str, returned: Returned) -> Identity:
        """Who signed in, from what GitHub sent the browser back with, given the sign-in
        that sent the browser to GitHub."""
        # Rebuilt from the parsed query, so Authlib reads the same code and state as
        # the route did however the browser spelt them.
        callback = f"{redirect_uri}?{urlencode({'code': returned.code, 'state': returned.state})}"
        async with self._client(app, redirect_uri) as client:
            try:
                await client.fetch_token(
                    EXCHANGE_URL,
                    grant_type="authorization_code",
                    authorization_response=callback,
                    state=returned.sent_state,
                    code_verifier=returned.code_verifier,
                )
                user = await client.get(USER_URL, headers={"Accept": "application/vnd.github+json"})
                user.raise_for_status()
                return Identity.model_validate_json(user.content)
            except MismatchingStateException as error:
                raise StateMismatchError(str(error)) from error
            except (AuthlibBaseError, httpx2.HTTPError, ValidationError) as error:
                raise GitHubError(str(error)) from error
