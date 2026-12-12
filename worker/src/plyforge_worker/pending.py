"""A worker's pending PGN uploads, oldest first. Only the index lives in memory."""

import contextlib
import hashlib
import logging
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
        self._bytes = 0

    def _path(self, batch_id: int) -> Path:
        return self._directory / f"{batch_id}.pgn.gz"

    def resume(self) -> None:
        """Recover complete uploads in write order after a restart."""
        self._sizes.clear()
        self._bytes = 0
        try:
            if not self._directory.exists():
                return
            with contextlib.suppress(OSError):
                self._temporary.unlink(missing_ok=True)
            entries = []
            for path in self._directory.iterdir():
                number = path.name.removesuffix(".pgn.gz")
                if not number.isdecimal() or path != self._path(int(number)):
                    continue
                if path.is_symlink() or not path.is_file():
                    continue
                info = path.stat()
                entries.append((info.st_mtime_ns, int(number), info.st_size))
            for _, batch_id, size in sorted(entries):
                self._sizes[batch_id] = size
                self._bytes += size
            self._trim()
        except OSError as error:
            logger.warning("Can't resume pending PGN uploads: %s", error)

    def add(self, batch_id: int, body: bytes) -> None:
        """Publish only a complete gzip file, even if the worker stops mid-write."""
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
        self._bytes -= self._sizes.pop(batch_id, 0)
        self._sizes[batch_id] = len(body)
        self._bytes += len(body)
        self._trim()

    def _trim(self) -> None:
        while self._bytes > self._limit:
            batch_id = next(iter(self._sizes))
            logger.warning(
                "Batch %d: dropping oldest PGN upload (queue over %d bytes)", batch_id, self._limit
            )
            self.remove(batch_id)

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
        self._bytes -= self._sizes.pop(batch_id, 0)
        try:
            self._path(batch_id).unlink(missing_ok=True)
        except OSError as error:
            logger.warning("Batch %d: can't remove pending PGN: %s", batch_id, error)
