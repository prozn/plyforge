"""Read credentials of private repos, and whether one is known to be read-only.

A credential is checked as read-only only where the host says what it may do: a
GitHub classic or OAuth token, by the scopes GitHub lists for it. Anything else can't be
verified, so people confirm it before it is saved. A credential is only ever sent to its
repo's own host.
"""

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from plyforge.github import GitHub
    from plyforge.models import Engine

GITHUB_HOST = "github.com"
# Scopes that grant no write access: GitHub's `read:` scopes, and reading emails.
_READ_ONLY_SCOPES = frozenset({"user:email"})


def _origin(repo_url: str) -> tuple[str, str | None, int | None]:
    """A repo URL's scheme, host and port."""
    if "://" in repo_url:
        url = urlsplit(repo_url)
        try:
            port = url.port
        except ValueError:
            port = None
        return url.scheme.lower(), url.hostname, port
    # An scp-like URL: `git@github.com:owner/repo.git`.
    user_host, _, _ = repo_url.partition(":")
    return "ssh", user_host.rpartition("@")[2].lower() or None, None


def same_origin(url: str, other: str) -> bool:
    """Whether two repo URLs are on the same scheme, host and port."""
    return _origin(url) == _origin(other)


def _host(repo_url: str) -> str | None:
    return _origin(repo_url)[1]


def credential_for(engine: Engine, url: str) -> str | None:
    """The Engine's credential, to fetch `url` with: only where `url` is on the scheme,
    host and port of the repo URL the credential was set for. A fork elsewhere, which any
    member may save, never receives it, so it can't be sent to a server a member
    controls; nor does a repo moved to another host, even while the credential is set."""
    set_for = engine.credential_repo_url
    if engine.credential is None or set_for is None or not same_origin(url, set_for):
        return None
    return engine.credential


async def verified_read_only(github: GitHub, repo_url: str, credential: str) -> bool:
    """Whether `credential` is known to grant no write access: a GitHub token, for a
    GitHub repo, whose every scope is a read-only one."""
    if _host(repo_url) != GITHUB_HOST:
        return False
    scopes = await github.token_scopes(credential)
    if scopes is None:
        return False
    return all(scope.startswith("read:") or scope in _READ_ONLY_SCOPES for scope in scopes)
