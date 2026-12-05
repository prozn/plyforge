"""The content-addressed file store, through its own interface: the cap on a file as it
arrives, staging, publishing for a commit with rollback, and removal.

Each kind of file kept by its hash has its own store; `test_books` covers the Book
uploads built on one.
"""

import hashlib
import io
from dataclasses import dataclass
from typing import TYPE_CHECKING

import anyio
import anyio.lowlevel
import pytest

from plyforge.file_store import ARCHIVE_HEADROOM, MB, FileStore, FileTooLarge, receive

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from pathlib import Path


async def body(*chunks: bytes) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


async def test_a_declared_size_over_the_cap_is_refused_before_a_byte_is_read() -> None:
    target = io.BytesIO()
    reads: list[bytes] = []

    async def watched() -> AsyncIterator[bytes]:
        reads.append(b"x")
        yield b"x"

    with pytest.raises(FileTooLarge, match=r"^The file is larger than 1 MB\.$"):
        await receive(target, watched(), MB, content_length=str(10 * MB))
    assert reads == []
    assert target.getvalue() == b""


async def test_an_upload_within_the_cap_and_its_headroom_arrives_whole() -> None:
    """Headroom allows a megabyte for an archive's headers around a file of exactly the
    cap, whatever size the request declared, or none."""
    target = io.BytesIO()
    await receive(
        target, body(b"x" * MB, b"x" * MB), MB, content_length=None, headroom=ARCHIVE_HEADROOM
    )
    assert target.getvalue() == b"x" * (2 * MB)


async def test_without_headroom_the_cap_is_exact() -> None:
    """A file kept as it was uploaded, such as a Network, may be exactly the cap."""
    exactly = io.BytesIO()
    await receive(exactly, body(b"x" * MB), MB, content_length=str(MB))
    assert len(exactly.getvalue()) == MB
    with pytest.raises(FileTooLarge):
        await receive(io.BytesIO(), body(b"x" * MB, b"x"), MB, content_length=None)
    with pytest.raises(FileTooLarge):
        await receive(io.BytesIO(), body(b"x"), MB, content_length=str(MB + 1))


async def test_an_upload_is_counted_as_it_streams_and_refused_once_past_the_cap() -> None:
    """A declared size within the cap does not let a longer body through."""
    target = io.BytesIO()
    with pytest.raises(FileTooLarge):
        await receive(
            target,
            body(b"x" * MB, b"x" * MB, b"x"),
            MB,
            content_length="5",
            headroom=ARCHIVE_HEADROOM,
        )
    assert len(target.getvalue()) == 2 * MB


class Failed(Exception):
    """The commit a file was published for failed."""


def stage(content: bytes) -> Callable[[Path], StagedFile]:
    """A stager that writes `content` into the staging directory it is given."""

    def write(staging: Path) -> StagedFile:
        path = staging / "staged"
        path.write_bytes(content)
        return StagedFile(path, hashlib.sha256(content).hexdigest())

    return write


@dataclass(frozen=True)
class StagedFile:
    path: Path
    sha256: str


async def committed_is(value: bool) -> bool:
    """Stands in for `committed`, saying whether the commit went through."""
    return value


async def test_a_staged_file_published_for_a_commit_is_kept_by_its_hash(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "files")
    async with store.staged(stage(b"content")) as staged, store.adding:
        assert staged.path.read_bytes() == b"content"
        assert not store.has(staged.sha256)
        async with store.publishing(staged, committed=lambda: committed_is(False)):
            pass
    assert store.has(staged.sha256)
    assert store.path(staged.sha256) == tmp_path / "files" / hashlib.sha256(b"content").hexdigest()
    assert store.path(staged.sha256).read_bytes() == b"content"
    assert list(store.staging.iterdir()) == []


async def test_a_staged_file_not_published_is_gone_after_the_block(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "files")
    async with store.staged(stage(b"content")) as staged:
        pass
    assert not staged.path.exists()
    assert not store.has(staged.sha256)


async def test_a_file_published_for_a_commit_that_failed_is_removed(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "files")
    async with store.staged(stage(b"content")) as staged, store.adding:
        with pytest.raises(Failed):
            async with store.publishing(staged, committed=lambda: committed_is(False)):
                raise Failed
    assert not store.has(staged.sha256)


async def test_a_file_stays_when_its_commit_raised_but_went_through_after_all(
    tmp_path: Path,
) -> None:
    store = FileStore(tmp_path / "files")
    async with store.staged(stage(b"content")) as staged, store.adding:
        with pytest.raises(Failed):
            async with store.publishing(staged, committed=lambda: committed_is(True)):
                raise Failed
    assert store.path(staged.sha256).read_bytes() == b"content"


async def test_a_file_published_for_a_commit_that_was_cancelled_is_removed(
    tmp_path: Path,
) -> None:
    """Checking whether the commit went through waits on the database, which the
    cancellation must not cut short."""
    store = FileStore(tmp_path / "files")

    async def not_committed() -> bool:
        await anyio.lowlevel.checkpoint()
        return False

    async with store.staged(stage(b"content")) as staged, store.adding:
        with anyio.CancelScope() as scope:
            async with store.publishing(staged, committed=not_committed):
                scope.cancel()
                await anyio.lowlevel.checkpoint()
    assert not store.has(staged.sha256)


async def test_a_removed_file_is_gone_and_removing_it_again_is_harmless(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "files")
    async with (
        store.staged(stage(b"content")) as staged,
        store.adding,
        store.publishing(staged, committed=lambda: committed_is(False)),
    ):
        pass
    store.remove(staged.sha256)
    store.remove(staged.sha256)
    assert not store.has(staged.sha256)


def test_a_scratch_file_for_an_upload_is_removed_afterwards(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "files")
    with store.scratch() as (path, file):
        file.write(b"arriving")
        file.flush()
        assert path.read_bytes() == b"arriving"
    assert not path.exists()
