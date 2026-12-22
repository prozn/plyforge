"""A worker's pending PGN uploads, oldest first. Only the index lives in memory."""

import contextlib
import hashlib
import logging
import stat
from collections import OrderedDict
from typing import TYPE_CHECKING

import anyio

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

logger = logging.getLogger(__name__)

# About two days on a worker producing 2-3 MiB every 15 minutes.
DEFAULT_PENDING_BYTES = 512 * 1024**2


class PendingPgns:
    """The worker's Lanes add files while one uploader reads and removes them.

    Disk operations run one at a time off the event loop. The queue stays available
    during HTTP and backoff, so an upload can be evicted between attempts.
    """

    def __init__(self, directory: Path, url: str, limit: int = DEFAULT_PENDING_BYTES) -> None:
        # A worker can change instances without changing home. Batch IDs are local
        # to an instance, and its games must never be sent to another one.
        self._directory = directory / hashlib.sha256(url.rstrip("/").encode()).hexdigest()
        self._temporary = self._directory / "upload.tmp"
        self._lock = anyio.Lock()
        self._limit = limit
        self._sizes: OrderedDict[int, int] = OrderedDict()
        self._needs_rescan = False

    async def _on_disk[T, *Args](self, operation: Callable[[*Args], T], *args: *Args) -> T:
        async with self._lock:
            return await anyio.to_thread.run_sync(operation, *args)

    async def rescan(self) -> None:
        """Recover complete uploads in write order after a restart or disk error."""
        await self._on_disk(self._rescan)

    async def add(self, batch_id: int, body: bytes) -> None:
        """Publish only a complete gzip file, even if the worker stops mid-write."""
        await self._on_disk(self._add, batch_id, body)

    async def oldest(self) -> int | None:
        async with self._lock:
            return next(iter(self._sizes), None)

    async def read(self, batch_id: int) -> bytes | None:
        return await self._on_disk(self._read, batch_id)

    async def remove(self, batch_id: int) -> None:
        await self._on_disk(self._remove, batch_id)

    def _path(self, batch_id: int) -> Path:
        return self._directory / f"{batch_id}.pgn.gz"

    def _rescan(self) -> None:
        self._sizes.clear()
        self._needs_rescan = False
        with contextlib.suppress(OSError):
            self._temporary.unlink(missing_ok=True)
        try:
            paths = list(self._directory.iterdir())
        except FileNotFoundError:
            return
        except OSError as error:
            logger.warning("Can't resume pending PGN uploads: %s", error)
            self._needs_rescan = True
            return

        entries = []
        for path in paths:
            number = path.name.removesuffix(".pgn.gz")
            if not number.isdecimal() or path != self._path(int(number)):
                continue
            try:
                info = path.lstat()
            except OSError as error:
                logger.warning("Can't inspect pending PGN %s: %s", path, error)
                self._needs_rescan = True
                continue
            if stat.S_ISREG(info.st_mode):
                entries.append((info.st_mtime_ns, int(number), info.st_size))
        for _, batch_id, size in sorted(entries):
            self._sizes[batch_id] = size
        self._make_room(0)

    def _add(self, batch_id: int, body: bytes) -> None:
        # If a previous scan or deletion failed, account for what is actually
        # on disk before accepting another file.
        if self._needs_rescan:
            self._rescan()
        if self._needs_rescan or not self._make_room(len(body)):
            logger.warning("Batch %d: no room for its PGN in the upload queue", batch_id)
            return
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            with self._temporary.open("xb") as file:
                file.write(body)
            self._temporary.replace(self._path(batch_id))
        except OSError as error:
            with contextlib.suppress(OSError):
                self._temporary.unlink(missing_ok=True)
            logger.warning("Batch %d: can't queue its PGN: %s", batch_id, error)
            return
        self._sizes[batch_id] = len(body)

    def _make_room(self, incoming: int) -> bool:
        if incoming > self._limit:
            return False
        total = sum(self._sizes.values()) + incoming
        while total > self._limit:
            batch_id = next(iter(self._sizes))
            logger.warning(
                "Batch %d: dropping oldest PGN upload (queue limit %d bytes)", batch_id, self._limit
            )
            total -= self._sizes[batch_id]
            self._remove(batch_id)
            if self._needs_rescan:
                return False
        return True

    def _read(self, batch_id: int) -> bytes | None:
        if batch_id not in self._sizes:
            return None
        try:
            return self._path(batch_id).read_bytes()
        except OSError as error:
            logger.warning("Batch %d: can't read pending PGN: %s", batch_id, error)
            return None

    def _remove(self, batch_id: int) -> None:
        self._sizes.pop(batch_id, None)
        try:
            self._path(batch_id).unlink(missing_ok=True)
        except OSError as error:
            self._needs_rescan = True
            logger.warning("Batch %d: can't remove pending PGN: %s", batch_id, error)
