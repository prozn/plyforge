"""A fake GitHub OAuth provider: the authorize page, the token exchange and `/user`.

It also issues classic personal access tokens with chosen scopes, which `/user` lists
in `X-OAuth-Scopes` as GitHub does; a fine-grained token gets no such header.

The instance reaches it over an `httpx2.MockTransport`, as it would reach github.com.
A test plays the person at GitHub's authorize page with `authorize` or `deny`: each
takes the URL the instance redirected the browser to and returns the URL GitHub would
send the browser back to.

It follows GitHub's documented web application flow: the token endpoint answers 200
with an `error` field for a bad code, and a code works once, only for the app and the
redirect URI it was issued to, and, if the authorize request carried a PKCE challenge,
only with the verifier that matches it.
"""

import base64
import hashlib
import itertools
import json
import secrets
from dataclasses import dataclass, field

import httpx2

AUTHORIZE = "https://github.com/login/oauth/authorize"


@dataclass
class _Grant:
    login: str
    client_id: str
    redirect_uri: str
    # The PKCE S256 challenge, if the authorize request sent one.
    code_challenge: str | None


@dataclass
class FakeGitHub:
    # The OAuth app registered at GitHub: its client ID, secret and callback URL.
    client_id: str = "Iv1.fakeclient"
    client_secret: str = "fake-client-secret"  # noqa: S105  # a fake app's secret
    callback_url: str = "http://plyforge.test/auth/github/callback"
    # GitHub accounts by login, with their numeric IDs.
    accounts: dict[str, int] = field(default_factory=dict)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1001))
    _codes: dict[str, _Grant] = field(default_factory=dict)
    _tokens: dict[str, str] = field(default_factory=dict)
    # Personal access tokens, with their scopes; None for a fine-grained token.
    _personal: dict[str, list[str] | None] = field(default_factory=dict)

    @property
    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self._handle)

    def account(self, login: str) -> int:
        """The ID of the GitHub account `login`, creating it if it's new."""
        if login not in self.accounts:
            self.accounts[login] = next(self._ids)
        return self.accounts[login]

    def classic_token(self, *scopes: str) -> str:
        """A classic personal access token of the account `octo`, with `scopes`."""
        token = f"ghp_{secrets.token_hex(10)}"
        self._personal[token] = list(scopes)
        return token

    def fine_grained_token(self) -> str:
        """A fine-grained personal access token, whose permissions GitHub doesn't list."""
        token = f"github_pat_{secrets.token_hex(10)}"
        self._personal[token] = None
        return token

    def rename(self, login: str, new_login: str) -> None:
        """Change an account's login, as GitHub lets people do; its ID stays."""
        self.accounts[new_login] = self.accounts.pop(login)

    def authorize(self, location: str, login: str) -> str:
        """Approve the app as `login` on the page at `location`; returns the callback URL
        with a code."""
        url = self._authorize_page(location)
        self.account(login)
        code = secrets.token_hex(10)
        redirect_uri = url.params["redirect_uri"]
        self._codes[code] = _Grant(
            login, url.params["client_id"], redirect_uri, url.params.get("code_challenge")
        )
        return str(httpx2.URL(redirect_uri).copy_merge_params({"code": code, **_state(url)}))

    def deny(self, location: str) -> str:
        """Cancel at the authorize page; returns the callback URL with GitHub's error."""
        url = self._authorize_page(location)
        params = {"error": "access_denied", **_state(url)}
        return str(httpx2.URL(url.params["redirect_uri"]).copy_merge_params(params))

    def _authorize_page(self, location: str) -> httpx2.URL:
        url = httpx2.URL(location)
        _check(str(url.copy_with(query=None)) == AUTHORIZE, f"not GitHub's page: {location}")
        # GitHub refuses a redirect URI outside the app's callback URL.
        _check(url.params["redirect_uri"] == self.callback_url, f"bad redirect: {location}")
        _check(url.params["client_id"] == self.client_id, f"unknown app: {location}")
        if "code_challenge" in url.params:
            _check(url.params.get("code_challenge_method") == "S256", "PKCE is S256 only")
        return url

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "github.com" and request.url.path == "/login/oauth/access_token":
            return self._exchange(request)
        if request.url.host == "api.github.com" and request.url.path == "/user":
            return self._user(request)
        return httpx2.Response(404, json={"message": "Not Found"})

    def _exchange(self, request: httpx2.Request) -> httpx2.Response:
        _check(request.method == "POST", "the token exchange is a POST")
        # Without it GitHub answers form-encoded.
        _check(request.headers.get("accept") == "application/json", "send Accept: JSON")
        form = dict(httpx2.QueryParams(request.content.decode()))
        # An OAuth app's web flow exchanges codes only.
        _check(form.get("grant_type") == "authorization_code", f"grant: {form.get('grant_type')}")
        if (form.get("client_id"), form.get("client_secret")) != (
            self.client_id,
            self.client_secret,
        ):
            return httpx2.Response(200, json={"error": "incorrect_client_credentials"})
        grant = self._codes.pop(form.get("code", ""), None)
        if grant is None or (grant.client_id, grant.redirect_uri) != (
            form["client_id"],
            form.get("redirect_uri"),
        ):
            return httpx2.Response(200, json={"error": "bad_verification_code"})
        if grant.code_challenge is not None and grant.code_challenge != _s256(
            form.get("code_verifier", "")
        ):
            return httpx2.Response(200, json={"error": "bad_verification_code"})
        token = f"gho_{secrets.token_hex(10)}"
        self._tokens[token] = grant.login
        return httpx2.Response(
            200, json={"access_token": token, "token_type": "bearer", "scope": ""}
        )

    def _user(self, request: httpx2.Request) -> httpx2.Response:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and token in self._personal:
            scopes = self._personal[token]
            headers = {} if scopes is None else {"X-OAuth-Scopes": ", ".join(scopes)}
            body = {"login": "octo", "id": self.account("octo"), "name": None, "type": "User"}
            return httpx2.Response(200, content=json.dumps(body), headers=headers)
        login = self._tokens.get(token) if scheme.lower() == "bearer" else None
        if login is None or login not in self.accounts:
            return httpx2.Response(401, json={"message": "Bad credentials"})
        body = {"login": login, "id": self.accounts[login], "name": None, "type": "User"}
        return httpx2.Response(200, content=json.dumps(body))


class FakeGitHubError(Exception):
    """The instance used GitHub in a way the real one would refuse outright."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise FakeGitHubError(message)


def _s256(verifier: str) -> str:
    """RFC 7636's S256 challenge for `verifier`."""
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _state(url: httpx2.URL) -> dict[str, str]:
    return {"state": url.params["state"]} if "state" in url.params else {}
