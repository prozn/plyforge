"""Read credentials of private repos, and whether one is known to be read-only.

A credential is checked as read-only only where the host says what it may do: a
GitHub classic or OAuth token, by the scopes GitHub lists for it. Anything else can't be
verified, so people confirm it before it is saved.
"""

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from plyforge.github import GitHub

GITHUB_HOST = "github.com"
# Scopes that grant no write access: GitHub's `read:` scopes, and reading emails.
_READ_ONLY_SCOPES = frozenset({"user:email"})


def _host(repo_url: str) -> str | None:
    if "://" in repo_url:
        return urlsplit(repo_url).hostname
    # An scp-like URL: `git@github.com:owner/repo.git`.
    user_host, _, _ = repo_url.partition(":")
    return user_host.rpartition("@")[2].lower() or None


async def verified_read_only(github: GitHub, repo_url: str, credential: str) -> bool:
    """Whether `credential` is known to grant no write access: a GitHub token, for a
    GitHub repo, whose every scope is a read-only one."""
    if _host(repo_url) != GITHUB_HOST:
        return False
    scopes = await github.token_scopes(credential)
    if scopes is None:
        return False
    return all(scope.startswith("read:") or scope in _READ_ONLY_SCOPES for scope in scopes)
