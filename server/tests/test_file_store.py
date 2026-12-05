"""The content-addressed file store, through its own interface: the cap on a file as it
arrives, staging, publishing for a commit with rollback, and removal.

Books and Networks each keep their files in one; `test_books` covers the Book uploads
built on it.
"""

import hashlib
import io
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from plyforge.file_store import MB, FileStore, FileTooLarge, arrival_writer

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def test_a_declared_size_over_the_cap_is_refused_before_a_byte_arrives() -> None:
    target = io.BytesIO()
    writer = arrival_writer(target, MB)
    with pytest.raises(FileTooLarge, match="larger than 1 MB"):
        writer.expect(10 * MB)
    assert target.getvalue() == b""


def test_a_file_is_counted_as_it_streams_and_refused_once_past_the_cap() -> None:
    """The arrival cap allows a megabyte for an archive's headers around a file of
    exactly the cap."""
    target = io.BytesIO()
    writer = arrival_writer(target, MB)
    writer.expect(2 * MB)
    writer.write(b"x" * MB)
    writer.write(b"x" * MB)
    assert writer.size == 2 * MB
    with pytest.raises(FileTooLarge):
        writer.write(b"x")
    assert len(target.getvalue()) == 2 * MB


class Failed(Exception):
    """The commit a file was published for."""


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


async def answer(value: bool) -> bool:  # stands in for `committed`
    return value


async def test_a_staged_file_published_for_a_commit_is_kept_by_its_hash(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "files")
    async with store.staged(stage(b"content")) as staged, store.adding:
        assert staged.path.read_bytes() == b"content"
        assert not store.has(staged.sha256)
        async with store.publishing(staged, committed=lambda: answer(False)):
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
            async with store.publishing(staged, committed=lambda: answer(False)):
                raise Failed
    assert not store.has(staged.sha256)


async def test_a_file_stays_when_its_commit_raised_but_went_through_after_all(
    tmp_path: Path,
) -> None:
    store = FileStore(tmp_path / "files")
    async with store.staged(stage(b"content")) as staged, store.adding:
        with pytest.raises(Failed):
            async with store.publishing(staged, committed=lambda: answer(True)):
                raise Failed
    assert store.path(staged.sha256).read_bytes() == b"content"


async def test_a_removed_file_is_gone_and_removing_it_again_is_harmless(tmp_path: Path) -> None:
    store = FileStore(tmp_path / "files")
    async with (
        store.staged(stage(b"content")) as staged,
        store.adding,
        store.publishing(staged, committed=lambda: answer(False)),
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
