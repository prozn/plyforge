"""GitHub's OAuth web application flow: where to send the browser, and who came back.

https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx2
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


def callback_url(settings: Settings) -> str:
    return settings.public_url + CALLBACK_PATH


class GitHubError(Exception):
    """GitHub didn't say who signed in: the code was bad, or GitHub couldn't be reached."""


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


class Identity(BaseModel):
    """A GitHub account. Its ID never changes; its login can."""

    id: int
    login: str


class _Token(BaseModel):
    access_token: str


class GitHub:
    """Talks to GitHub over `transport`, which tests replace with a fake GitHub."""

    def __init__(self, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    @staticmethod
    def authorize_url(app: OAuthApp, redirect_uri: str, state: str) -> str:
        """GitHub's page asking the person to let the app read their public profile."""
        params = {"client_id": app.client_id, "redirect_uri": redirect_uri, "state": state}
        return str(httpx2.URL(AUTHORIZE_URL, params=params))

    async def identity(self, app: OAuthApp, code: str, redirect_uri: str) -> Identity:
        """Exchange the code GitHub sent the browser back with for the account it names."""
        async with httpx2.AsyncClient(transport=self._transport, timeout=TIMEOUT_SECONDS) as http:
            try:
                exchanged = await http.post(
                    TOKEN_URL,
                    data={
                        "client_id": app.client_id,
                        "client_secret": app.client_secret,
                        "code": code,
                        "redirect_uri": redirect_uri,
                    },
                    headers={"Accept": "application/json"},
                )
                # A bad code still answers 200, with an `error` and no token.
                token = _Token.model_validate_json(exchanged.content)
                user = await http.get(
                    USER_URL,
                    headers={
                        "Authorization": f"Bearer {token.access_token}",
                        "Accept": "application/vnd.github+json",
                    },
                )
                user.raise_for_status()
                return Identity.model_validate_json(user.content)
            except (httpx2.HTTPError, ValidationError) as error:
                raise GitHubError(str(error)) from error
