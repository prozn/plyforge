"""Server-side bare mirrors of Engine repos.

Revisions resolve against these mirrors with plain git, so the instance depends on
no git host's API: any host that git can clone from works.
"""

import logging
import os
import re
import shutil
from typing import TYPE_CHECKING

import anyio

from plyforge_protocol import credential_env

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

# Never wait for a password prompt, and read no system git config.
_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_ASKPASS": "true"}
_TIMEOUT_SECONDS = 300
_SCP_LIKE = re.compile(r"^[\w.-]+@[\w.-]+:[^/].*$")
_REMOTE_SCHEMES = ("https://", "http://", "ssh://", "git://")
# A commit message's `Bench: 1234567` line, as OpenBench reads it.
_BENCH_LINE = re.compile(r"^\s*bench\s*:\s*(\d+)\s*$", re.IGNORECASE | re.MULTILINE)


class MirrorError(Exception):
    """A git command against a repo or a mirror failed."""


def repo_url_allowed(url: str, *, allow_file: bool) -> bool:
    """Whether the instance may clone `url`: a remote URL, or `file://` when allowed."""
    if url.startswith(_REMOTE_SCHEMES) or _SCP_LIKE.match(url):
        return True
    return allow_file and url.startswith("file://")


def mirror_name(engine_id: int, fork_of: int | None = None) -> str:
    """The mirror of an Engine's repo, or of the fork the member `fork_of` saved."""
    return str(engine_id) if fork_of is None else f"{engine_id}-fork-{fork_of}"


class Mirrors:
    """Bare mirrors under `root`, one per Engine and one per saved fork, by `mirror_name`."""

    def __init__(self, root: Path, *, allow_file: bool) -> None:
        self._root = root
        self._allow_file = allow_file

    def _path(self, name: str) -> Path:
        return self._root / f"{name}.git"

    async def create(self, name: str, url: str, credential: str | None = None) -> None:
        """Clone `url` as the mirror `name`, replacing any stale one."""
        path = self._path(name)
        await anyio.to_thread.run_sync(lambda: shutil.rmtree(path, ignore_errors=True))
        await anyio.Path(self._root).mkdir(parents=True, exist_ok=True)
        try:
            await self._git(
                "clone", "--mirror", "--quiet", "--", url, str(path), credential=credential
            )
        except MirrorError:
            await anyio.to_thread.run_sync(lambda: shutil.rmtree(path, ignore_errors=True))
            raise

    async def remove(self, name: str) -> None:
        path = self._path(name)
        await anyio.to_thread.run_sync(lambda: shutil.rmtree(path, ignore_errors=True))

    async def fetch(self, name: str, url: str, credential: str | None = None) -> None:
        """Bring the mirror up to date with `url`, cloning it if there is none yet.

        It fetches `url` itself rather than a configured remote, in one git command, so
        a concurrent request can't point the fetch, and `credential`, somewhere else."""
        path = self._path(name)
        if not await anyio.Path(path).exists():
            await self.create(name, url, credential)
            return
        await self._git(
            "--git-dir", str(path), "fetch", "--prune", "--quiet", "--", url, "+refs/*:refs/*",
            credential=credential,
        )  # fmt: skip  # one git argument per item reads better than ruff's wrap

    async def resolve(
        self, name: str, url: str, ref: str, credential: str | None = None
    ) -> str | None:
        """Fetch the mirror, then pin `ref` (branch, tag, short or full SHA) to a commit."""
        await self.fetch(name, url, credential)
        try:
            sha = await self._git(
                "--git-dir", str(self._path(name)), "rev-parse", "--verify", "--quiet",
                "--end-of-options", f"{ref}^{{commit}}",
            )  # fmt: skip  # one git argument per item reads better than ruff's wrap
        except MirrorError:
            return None
        return sha.strip()

    async def commit_bench(self, name: str, sha: str) -> int | None:
        """The bench in the last `Bench:` line of the commit's message, if it has one.

        `sha` must be a commit `resolve` pinned, so the mirror already holds it."""
        path = str(self._path(name))
        message = await self._git("--git-dir", path, "log", "-1", "--format=%B", sha, "--")
        found = _BENCH_LINE.findall(message)
        return int(found[-1]) if found else None

    async def _git(self, *args: str, credential: str | None = None) -> str:
        protocol = "always" if self._allow_file else "never"
        command = ["git", "-c", f"protocol.file.allow={protocol}", *args]
        env = {**os.environ, **_GIT_ENV, **credential_env(credential)}
        try:
            with anyio.fail_after(_TIMEOUT_SECONDS):
                result = await anyio.run_process(command, env=env, check=False)
        except TimeoutError as error:
            raise MirrorError("git timed out") from error
        if result.returncode != 0:
            stderr = result.stderr.decode(errors="replace").strip()
            logger.info("git %s failed: %s", args[0:3], stderr)
            raise MirrorError(stderr or f"git exited with {result.returncode}")
        return result.stdout.decode()
