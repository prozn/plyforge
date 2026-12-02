"""GitHub's OAuth web application flow, through Authlib's OAuth 2.0 client.

Authlib builds the authorize URL with its `state` and PKCE challenge, checks the `state`
GitHub sends back, and exchanges the code for a token. This module only names GitHub's
endpoints and reads who signed in.

https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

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
TOKEN_URL = "https://github.com/login/oauth/access_token"  # noqa: S105  # an endpoint
USER_URL = "https://api.github.com/user"
TIMEOUT_SECONDS = 10.0
# Where GitHub sends the browser back to, under the instance's public URL.
CALLBACK_PATH = "/auth/github/callback"
# RFC 7636 allows 43 to 128 characters; this makes 64.
CODE_VERIFIER_BYTES = 48


def callback_url(settings: Settings) -> str:
    return settings.public_url + CALLBACK_PATH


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
        code_verifier = generate_token(CODE_VERIFIER_BYTES)
        client = self._client(app, redirect_uri)
        url, state = client.create_authorization_url(AUTHORIZE_URL, code_verifier=code_verifier)
        return Authorization(url=url, state=state, code_verifier=code_verifier)

    async def identity(
        self, app: OAuthApp, redirect_uri: str, callback: str, *, state: str, code_verifier: str
    ) -> Identity:
        """Who signed in, from the `callback` URL GitHub sent the browser back to, given
        the `state` and code verifier of the sign-in that sent the browser to GitHub."""
        async with self._client(app, redirect_uri) as client:
            try:
                await client.fetch_token(
                    TOKEN_URL,
                    authorization_response=callback,
                    state=state,
                    code_verifier=code_verifier,
                )
                user = await client.get(USER_URL, headers={"Accept": "application/vnd.github+json"})
                user.raise_for_status()
                return Identity.model_validate_json(user.content)
            except MismatchingStateException as error:
                raise StateMismatchError(str(error)) from error
            except (AuthlibBaseError, httpx2.HTTPError, ValidationError) as error:
                raise GitHubError(str(error)) from error
