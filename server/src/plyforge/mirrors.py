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


class Mirrors:
    """One bare mirror per Engine under `root`, named by the Engine's ID."""

    def __init__(self, root: Path, *, allow_file: bool) -> None:
        self._root = root
        self._allow_file = allow_file

    def _path(self, engine_id: int) -> Path:
        return self._root / f"{engine_id}.git"

    async def create(self, engine_id: int, url: str) -> None:
        """Clone `url` as the Engine's mirror, replacing any stale one."""
        path = self._path(engine_id)
        await anyio.to_thread.run_sync(lambda: shutil.rmtree(path, ignore_errors=True))
        await anyio.Path(self._root).mkdir(parents=True, exist_ok=True)
        try:
            await self._git("clone", "--mirror", "--quiet", "--", url, str(path))
        except MirrorError:
            await anyio.to_thread.run_sync(lambda: shutil.rmtree(path, ignore_errors=True))
            raise

    async def resolve(self, engine_id: int, ref: str) -> str | None:
        """Fetch the mirror, then pin `ref` (branch, tag, short or full SHA) to a commit."""
        path = str(self._path(engine_id))
        await self._git("--git-dir", path, "fetch", "--prune", "--quiet", "origin")
        try:
            sha = await self._git(
                "--git-dir", path, "rev-parse", "--verify", "--quiet", "--end-of-options",
                f"{ref}^{{commit}}",
            )  # fmt: skip  # one git argument per item reads better than ruff's wrap
        except MirrorError:
            return None
        return sha.strip()

    async def commit_bench(self, engine_id: int, sha: str) -> int | None:
        """The bench in the last `Bench:` line of the commit's message, if it has one.

        `sha` must be a commit `resolve` pinned, so the mirror already holds it."""
        path = str(self._path(engine_id))
        message = await self._git("--git-dir", path, "log", "-1", "--format=%B", sha, "--")
        found = _BENCH_LINE.findall(message)
        return int(found[-1]) if found else None

    async def _git(self, *args: str) -> str:
        protocol = "always" if self._allow_file else "never"
        command = ["git", "-c", f"protocol.file.allow={protocol}", *args]
        try:
            with anyio.fail_after(_TIMEOUT_SECONDS):
                result = await anyio.run_process(
                    command, env={**os.environ, **_GIT_ENV}, check=False
                )
        except TimeoutError as error:
            raise MirrorError("git timed out") from error
        if result.returncode != 0:
            stderr = result.stderr.decode(errors="replace").strip()
            logger.info("git %s failed: %s", args[0:3], stderr)
            raise MirrorError(stderr or f"git exited with {result.returncode}")
        return result.stdout.decode()
