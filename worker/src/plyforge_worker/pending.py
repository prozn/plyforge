"""A worker's pending PGN uploads, oldest first. Only the index lives in memory."""

import contextlib
import hashlib
import logging
import stat
from collections import OrderedDict
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

# About two days on a worker producing 2-3 MiB every 15 minutes.
DEFAULT_PENDING_BYTES = 512 * 1024**2


class PendingPgns:
    """One producer adds files while one uploader reads and removes them.

    The caller serializes disk operations, never holding the queue during HTTP or
    backoff. An upload may therefore be evicted between attempts.
    """

    def __init__(self, directory: Path, url: str, limit: int = DEFAULT_PENDING_BYTES) -> None:
        # A worker can change instances without changing home. Batch IDs are local
        # to an instance, and its games must never be sent to another one.
        self._directory = directory / hashlib.sha256(url.rstrip("/").encode()).hexdigest()
        self._temporary = self._directory / "upload.tmp"
        self._limit = limit
        self._sizes: OrderedDict[int, int] = OrderedDict()
        self._rescan = False

    def _path(self, batch_id: int) -> Path:
        return self._directory / f"{batch_id}.pgn.gz"

    def resume(self) -> None:
        """Recover complete uploads in write order after a restart."""
        self._sizes.clear()
        self._rescan = False
        with contextlib.suppress(OSError):
            self._temporary.unlink(missing_ok=True)
        try:
            paths = list(self._directory.iterdir())
        except FileNotFoundError:
            return
        except OSError as error:
            logger.warning("Can't resume pending PGN uploads: %s", error)
            self._rescan = True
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
                self._rescan = True
                continue
            if stat.S_ISREG(info.st_mode):
                entries.append((info.st_mtime_ns, int(number), info.st_size))
        for _, batch_id, size in sorted(entries):
            self._sizes[batch_id] = size
        self._make_room(0)

    def add(self, batch_id: int, body: bytes) -> None:
        """Publish only a complete gzip file, even if the worker stops mid-write."""
        # If a previous scan or deletion failed, account for what is actually
        # on disk before accepting another file.
        if self._rescan:
            self.resume()
        if self._rescan or not self._make_room(len(body)):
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
            self.remove(batch_id)
            if self._rescan:
                return False
        return True

    def oldest(self) -> int | None:
        return next(iter(self._sizes), None)

    def read(self, batch_id: int) -> bytes | None:
        if batch_id not in self._sizes:
            return None
        try:
            return self._path(batch_id).read_bytes()
        except OSError as error:
            logger.warning("Batch %d: can't read pending PGN: %s", batch_id, error)
            return None

    def remove(self, batch_id: int) -> None:
        self._sizes.pop(batch_id, None)
        try:
            self._path(batch_id).unlink(missing_ok=True)
        except OSError as error:
            self._rescan = True
            logger.warning("Batch %d: can't remove pending PGN: %s", batch_id, error)
