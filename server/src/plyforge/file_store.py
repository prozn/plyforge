"""Content-addressed file storage: each file under its store's root, named by the full
SHA-256 of its content, so equal files share one however they arrived.

An upload arrives in a scratch file, capped as it streams. What the caller makes of it
(decompressed, checked, hashed) is staged next to the published files, then published
for the commit that records it and removed again if that commit fails. Each kind of
file has its own `FileStore`, with its own root under `/data` and its own `adding` lock.

A kind of file whose records workers may fetch it by says which records are live, so
`live_file` finds the file a hash names in whichever store holds a live one. What a kind
takes on disk, and the orphaned files no live record names, come from `disk_usage`.
"""

import contextlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TYPE_CHECKING, Protocol

import anyio

if TYPE_CHECKING:
    from collections.abc import (
        AsyncGenerator,
        AsyncIterable,
        Awaitable,
        Callable,
        Collection,
        Generator,
        Iterable,
    )

    from sqlalchemy.ext.asyncio import AsyncSession

MB = 1024 * 1024
# What a compressed file may hold beyond its content: its headers, or the little a
# format adds to text it can't shrink.
ARCHIVE_HEADROOM = MB


class FileTooLarge(Exception):
    """The file is larger than the instance allows."""


class CappedWriter:
    """Writes to `target`, raising FileTooLarge with `message` once more than `cap`
    bytes came."""

    def __init__(self, target: IO[bytes], cap: int, message: str) -> None:
        self.size = 0
        self._target = target
        self._cap = cap
        self._message = message

    def expect(self, size: int) -> None:
        """Refuse at once what is declared to be `size` bytes, if that passes the cap."""
        if size > self._cap:
            raise FileTooLarge(self._message)

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        self.expect(self.size)
        self._target.write(chunk)


async def receive(
    target: IO[bytes],
    body: AsyncIterable[bytes],
    cap: int,
    content_length: str | None,
    *,
    headroom: int = 0,
) -> None:
    """Write an upload to `target` as it arrives and flush it.

    Raises FileTooLarge at once if `content_length`, the size the request declared,
    passes the cap, and otherwise as soon as the body does. `headroom` allows that many
    bytes over `cap`, such as `ARCHIVE_HEADROOM` for an archive's own headers around
    content of exactly `cap` bytes; without it the cap is exact."""
    capped = CappedWriter(target, cap + headroom, f"The file is larger than {cap // MB} MB.")
    if content_length is not None and content_length.isdigit():
        capped.expect(int(content_length))
    async for chunk in body:
        capped.write(chunk)
    target.flush()


class Staged(Protocol):
    """A file staged in a store's staging directory, under the hash it will be
    published as."""

    @property
    def path(self) -> Path: ...

    @property
    def sha256(self) -> str: ...


class FileStore:
    """Files under `root`, each named by the SHA-256 of its content."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.staging = root / ".staging"
        # Held while a file is checked for, recorded, published and committed.
        self.adding = anyio.Lock()

    def path(self, sha256: str) -> Path:
        return self.root / sha256

    def has(self, sha256: str) -> bool:
        return self.path(sha256).is_file()

    def remove(self, sha256: str) -> None:
        self.path(sha256).unlink(missing_ok=True)

    async def usage(self, live: Iterable[str]) -> DiskUsage:
        """What the store takes on disk, given the hash of each file a live record names;
        a hash may come more than once."""
        recorded = {self.path(sha256) for sha256 in live}
        return await anyio.to_thread.run_sync(disk_usage, self.root, recorded)

    def _staging_dir(self) -> Path:
        """The staging directory, created if it is not there yet. Blocking."""
        self.staging.mkdir(parents=True, exist_ok=True)
        return self.staging

    @contextlib.contextmanager
    def scratch(self) -> Generator[tuple[Path, IO[bytes]]]:
        """A scratch file in the staging directory for an upload as it arrived, removed
        afterwards."""
        with tempfile.NamedTemporaryFile(dir=self._staging_dir(), prefix="raw-") as file:
            yield Path(file.name), file

    @contextlib.asynccontextmanager
    async def staged[S: Staged](self, stage: Callable[[Path], S]) -> AsyncGenerator[S]:
        """Stage a file for the block: `stage` writes it into the staging directory it is
        given, outside the event loop, and says where and under which hash. The staged
        copy is gone afterwards, whether it was published or not."""
        staged = await anyio.to_thread.run_sync(lambda: stage(self._staging_dir()))
        try:
            yield staged
        finally:
            staged.path.unlink(missing_ok=True)

    def publish(self, staged: Staged) -> None:
        """Move a staged file into place. Equal files have equal bytes, so replacing one
        published at the same time is harmless."""
        os.replace(staged.path, self.path(staged.sha256))

    @contextlib.asynccontextmanager
    async def publishing(
        self, staged: Staged, committed: Callable[[], Awaitable[bool]]
    ) -> AsyncGenerator[None]:
        """Publish a staged file for the commit the block makes, so a committed record
        always has its file. If the block fails, the file is removed again unless
        `committed` says the commit went through after all. Hold `adding`."""
        self.publish(staged)
        try:
            yield
        except BaseException:
            # Shielded, so a request cancelled mid-commit still tidies up after itself.
            with anyio.CancelScope(shield=True):
                if not await committed():
                    self.remove(staged.sha256)
            raise


@dataclass(frozen=True)
class DiskUsage:
    """What a kind of file takes on disk: the bytes of the files its live records name,
    and the orphaned files no live record names, such as a deleted record's file that
    stayed behind. A file being added is orphaned for the moment between publishing
    it and committing its record."""

    bytes: int = 0
    orphaned_files: int = 0
    orphaned_bytes: int = 0


def disk_usage(root: Path, recorded: Collection[Path]) -> DiskUsage:
    """What the files under `root` take as they are on disk, its staging directory left
    out: those at `recorded` paths are live, any other is orphaned, and a recorded file
    that isn't here counts nothing. Blocking: call it outside the event loop."""
    used = orphaned_files = orphaned_bytes = 0
    if not root.is_dir():
        return DiskUsage()
    for directory, subdirectories, names in root.walk():
        if directory == root and ".staging" in subdirectories:
            subdirectories.remove(".staging")
        for name in names:
            path = directory / name
            try:
                size = path.stat().st_size
            except FileNotFoundError:
                # Removed since the directory was listed, or a link to nothing.
                continue
            if path in recorded:
                used += size
            else:
                orphaned_files += 1
                orphaned_bytes += size
    return DiskUsage(used, orphaned_files, orphaned_bytes)


@dataclass(frozen=True)
class DiskSpace:
    """The size of a disk and the space free on it for the instance to use."""

    total_bytes: int
    free_bytes: int


def disk_space(path: Path) -> DiskSpace:
    """The disk that holds `path`, or that will once it is created. Blocking: call it
    outside the event loop."""
    existing = next(candidate for candidate in (path, *path.parents) if candidate.exists())
    usage = shutil.disk_usage(existing)
    return DiskSpace(total_bytes=usage.total, free_bytes=usage.free)


class RecordedStore(Protocol):
    """A store whose files have records, such as Books, that say whether a file is live."""

    def path(self, sha256: str) -> Path: ...

    async def is_live(self, db: AsyncSession, sha256: str) -> bool:
        """Whether a record that isn't deleted names the file `sha256`."""
        ...


async def live_file(db: AsyncSession, stores: Iterable[RecordedStore], sha256: str) -> Path | None:
    """The file named `sha256` in the first of `stores` where a live record names it and
    the file is here; None if there is none. A file whose only records are deleted is
    never found, should it have stayed behind."""
    for store in stores:
        path = store.path(sha256)
        if await store.is_live(db, sha256) and path.is_file():
            return path
    return None
