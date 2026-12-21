"""The worker's file cache: the files Batches play with, such as Books, by SHA-256.

A file is downloaded from the instance into a partial file, resumed from the bytes
written so far when a transfer breaks off, checked against its full SHA-256 and only
then renamed into the cache under its hash. The cache is kept apart from the binary
cache and holds at most `limit` bytes, evicting the least recently used files first.

Only a fault in the file itself gives up on it: a SHA-256 that doesn't match, or an
instance that doesn't hold it, twice. A transfer that breaks off, or an instance that
is busy, failing or out of reach, is retried with backoff for as long as it takes,
resuming each time; the caller cancels the fetch if the Batch stops meanwhile.
"""

import contextlib
import hashlib
import logging
import os
from collections import Counter
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2

from plyforge_protocol import FILE_SIZE_HEADER, ProblemType
from plyforge_worker.instance import InstanceProblem

if TYPE_CHECKING:
    from collections.abc import Collection, Generator, Sequence
    from pathlib import Path

    from plyforge_worker.instance import InstanceClient

logger = logging.getLogger(__name__)

# The cache's size unless `--file-cache-size` says otherwise: 2 GB.
DEFAULT_FILE_CACHE_BYTES = 2 * 1024**3
# A file whose hash doesn't match, or that the instance lacks, is tried once more.
_ATTEMPTS = 2
# Waits between retries of a transfer that broke off or an instance that can't serve.
RETRY_SECONDS = 1.0
_MAX_RETRY_SECONDS = 300.0
_HASH_CHUNK_BYTES = 1024 * 1024


def file_cache_dir(home: Path) -> Path:
    """Where the file cache lives in the worker's home, apart from the binary cache."""
    return home / "files"


class FileError(Exception):
    """A file's SHA-256 didn't match, or the instance doesn't hold it, after one retry."""

    def __init__(self, sha256: str, message: str) -> None:
        super().__init__(message)
        self.sha256 = sha256


class _BadFile(Exception):
    """The file itself is at fault: its hash didn't match, or the instance lacks it."""


class _Interrupted(Exception):
    """The transfer broke off, or the instance couldn't serve it for now."""


def _fault(problem: InstanceProblem) -> type[_BadFile | _Interrupted] | None:
    """What a problem reply says of the file: the instance lacks it; or it may serve it
    later, being busy or failing, or the 404 isn't the instance's own, such as a
    proxy's. None when the instance refuses the worker itself."""
    if problem.type == ProblemType.FILE_NOT_FOUND:
        return _BadFile
    if (
        problem.status in {HTTPStatus.TOO_MANY_REQUESTS, HTTPStatus.NOT_FOUND}
        or problem.status >= HTTPStatus.INTERNAL_SERVER_ERROR
    ):
        return _Interrupted
    return None


def _file_size(response: httpx2.Response) -> int | None:
    """The file's own size, as the instance gives it in FILE_SIZE_HEADER."""
    size = response.headers.get(FILE_SIZE_HEADER, "")
    return int(size) if size.isdigit() else None


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _range_start(response: httpx2.Response) -> int | None:
    """Where a `206` reply's `Content-Range: bytes <start>-<end>/<size>` starts."""
    unit, _, rest = response.headers.get("content-range", "").partition(" ")
    start = rest.partition("-")[0]
    return int(start) if unit == "bytes" and start.isdigit() else None


async def _receive(instance: InstanceClient, sha256: str, partial: Path, offset: int) -> int | None:
    """Write the file into `partial` from byte `offset` on, or from the start if the
    instance sends the whole file. Returns the file's size, if the instance gives it."""
    async with instance.file(sha256, offset) as response:
        if response.status_code == HTTPStatus.PARTIAL_CONTENT:
            if _range_start(response) != offset or "content-encoding" in response.headers:
                await anyio.Path(partial).unlink(missing_ok=True)
                raise _Interrupted("the instance sent another byte range; starting again")
        else:
            offset = 0  # the whole file, from the start
        async with await anyio.open_file(partial, "ab" if offset else "wb") as out:
            async for chunk in response.aiter_bytes():
                await out.write(chunk)
        return _file_size(response)


class FileCache:
    """Files by SHA-256 under `root`, at most `limit` bytes of them."""

    def __init__(self, root: Path, limit: int = DEFAULT_FILE_CACHE_BYTES) -> None:
        self.root = root
        self.limit = limit
        # Downloads in progress, by SHA-256, resumed from where they stopped.
        self._partial = root / ".partial"
        # One fetch at a time, so the worker's Lanes never write one partial file at
        # once, and eviction never runs beside a download.
        self._lock = anyio.Lock()
        # Files a Lane plays with, by SHA-256, and how many Lanes do: never evicted.
        self._in_use: Counter[str] = Counter()

    @contextlib.contextmanager
    def in_use(self, files: Collection[str]) -> Generator[None]:
        """Keep `files` from eviction until the block ends, as a Lane does while it
        plays a Batch with them, whatever other Lanes fetch meanwhile."""
        self._in_use.update(files)
        try:
            yield
        finally:
            self._in_use.subtract(files)
            self._in_use += Counter()  # drops the counts at zero

    async def fetch(self, files: Sequence[str], instance: InstanceClient) -> dict[str, Path]:
        """Each of `files`, from the cache or downloaded from `instance`. Afterwards the
        cache is trimmed to its limit, keeping these files and those `in_use`, whatever
        their size.

        Raises FileError for the first file whose SHA-256 didn't match, or that the
        instance doesn't hold, after one retry; no copy of it is left in the cache.
        Raises InstanceProblem when the instance refuses the worker itself, such as
        `upgrade-required`. A fetch waits for one already under way."""
        async with self._lock:
            return await self._fetch(files, instance)

    async def _fetch(self, files: Sequence[str], instance: InstanceClient) -> dict[str, Path]:
        paths: dict[str, Path] = {}
        try:
            for sha256 in files:
                path = self.root / sha256
                if path.is_file():
                    os.utime(path)  # now the most recently used
                else:
                    await self._download(sha256, instance)
                paths[sha256] = path
        finally:
            # Also after a failed or cancelled fetch, whose partial file counts.
            self._evict(keep={*files, *self._in_use})
        return paths

    async def _download(self, sha256: str, instance: InstanceClient) -> None:
        faults = 0
        backoff = RETRY_SECONDS
        while True:
            try:
                await self._attempt(sha256, instance)
            except _BadFile as fault:
                faults += 1
                logger.warning("File %s: %s (attempt %d)", sha256[:12], fault, faults)
                if faults >= _ATTEMPTS:
                    (self._partial / sha256).unlink(missing_ok=True)
                    raise FileError(sha256, str(fault)) from fault
            except _Interrupted as interruption:
                logger.warning("File %s: %s; retrying in %.0fs", sha256[:12], interruption, backoff)
                await anyio.sleep(backoff)
                backoff = min(backoff * 2, _MAX_RETRY_SECONDS)
            else:
                return

    async def _attempt(self, sha256: str, instance: InstanceClient) -> None:
        self._partial.mkdir(parents=True, exist_ok=True)
        partial = self._partial / sha256
        offset = partial.stat().st_size if partial.exists() else 0
        if offset:
            logger.info("File %s: resuming from byte %d", sha256[:12], offset)
        else:
            logger.info("File %s: downloading", sha256[:12])
        try:
            size = await _receive(instance, sha256, partial, offset)
        except InstanceProblem as problem:
            if offset and problem.status == HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE:
                # The partial file is as long as the file, or longer: start it again.
                partial.unlink(missing_ok=True)
                return await self._attempt(sha256, instance)
            if (fault := _fault(problem)) is None:
                raise  # the instance refuses the worker, not the file
            raise fault(str(problem)) from problem
        except httpx2.RequestError as error:
            # What was written is the file's own bytes so far: the next attempt resumes.
            raise _Interrupted(f"the transfer broke off: {error}") from error
        written = partial.stat().st_size
        if size is not None and written < size:
            # The reply ended cleanly but short, as a cut gzip stream can: resume.
            raise _Interrupted(f"the transfer ended at byte {written} of {size}")
        digest = await anyio.to_thread.run_sync(_sha256_of, partial)
        if digest != sha256:
            partial.unlink()
            raise _BadFile(f"SHA-256 mismatch: got {digest}")
        partial.replace(self.root / sha256)

    def _evict(self, keep: Collection[str]) -> None:
        """Remove the least recently used files, other than `keep`, until the cache fits
        its limit. Partial downloads count, and go the same way."""
        partial = self._partial.iterdir() if self._partial.exists() else iter(())
        files = [path for path in (*self.root.iterdir(), *partial) if path.is_file()]
        stats = {path: path.stat() for path in files}
        total = sum(stat.st_size for stat in stats.values())
        for path in sorted(files, key=lambda path: stats[path].st_mtime):
            if total <= self.limit:
                return
            if path.name in keep:
                continue
            logger.info("File %s: evicted from the file cache", path.name[:12])
            path.unlink(missing_ok=True)
            total -= stats[path].st_size
        if total > self.limit:
            logger.warning(
                "The file cache holds %d bytes, over its %d-byte limit, for the Batches' files",
                total,
                self.limit,
            )
