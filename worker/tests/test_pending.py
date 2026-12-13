"""The worker's disk budget for pending PGNs, including after a restart."""

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from plyforge_worker.pending import PendingPgns

if TYPE_CHECKING:
    from os import stat_result

pytestmark = pytest.mark.anyio

INSTANCE = "https://plyforge.test"


async def test_an_upload_too_large_to_fit_does_not_evict_the_backlog(tmp_path: Path) -> None:
    pending = PendingPgns(tmp_path, INSTANCE, limit=4)
    await pending.add(1, b"fits")
    await pending.add(2, b"too big")

    assert await pending.read(1) == b"fits"
    assert await pending.read(2) is None


async def test_the_oldest_uploads_are_dropped_only_until_the_queue_fits(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pending = PendingPgns(tmp_path, INSTANCE, limit=8)
    await pending.add(10, b"aa")
    await pending.add(11, b"bbb")
    await pending.add(12, b"ccc")
    assert await pending.read(10) == b"aa"

    # Five more bytes require both of the first two uploads to go.
    await pending.add(13, b"ddddd")
    assert "Batch 10" in caplog.text
    assert "Batch 11" in caplog.text

    resumed = PendingPgns(tmp_path, INSTANCE, limit=8)
    await resumed.rescan()
    oldest = await resumed.oldest()
    assert oldest is not None
    assert await resumed.read(oldest) == b"ccc"
    assert await resumed.read(10) is None
    assert await resumed.read(11) is None
    assert await resumed.read(13) == b"ddddd"


async def test_switching_instances_never_sends_one_instances_games_to_another(
    tmp_path: Path,
) -> None:
    pending = PendingPgns(tmp_path, INSTANCE)
    await pending.add(1, b"private games")

    other = PendingPgns(tmp_path, "https://another.test")
    await other.rescan()
    assert await other.oldest() is None
    await other.add(1, b"other games")

    await pending.rescan()
    assert await pending.read(1) == b"private games"


async def test_a_failed_eviction_cannot_free_space_until_the_file_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = PendingPgns(tmp_path, INSTANCE, limit=4)
    await pending.add(1, b"full")

    def refuse_delete(path: Path, *, missing_ok: bool = False) -> None:
        raise PermissionError(path)

    with monkeypatch.context() as disk:
        disk.setattr(Path, "unlink", refuse_delete)
        await pending.add(2, b"lost")
        assert await pending.read(2) is None

    # Once deletion works again, the worker can make room for the next Batch.
    await pending.add(3, b"next")
    # Reopen with room for both files so startup eviction cannot mask a leak.
    resumed = PendingPgns(tmp_path, INSTANCE)
    await resumed.rescan()
    assert await resumed.read(1) is None
    assert await resumed.read(3) == b"next"


async def test_one_unreadable_entry_does_not_strand_the_other_uploads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = PendingPgns(tmp_path, INSTANCE)
    await pending.add(1, b"unavailable")
    await pending.add(2, b"ready")
    original_lstat = Path.lstat

    def inspect(path: Path) -> stat_result:
        if path.name == "1.pgn.gz":
            raise PermissionError(path)
        return original_lstat(path)

    resumed = PendingPgns(tmp_path, INSTANCE)
    with monkeypatch.context() as disk:
        disk.setattr(Path, "lstat", inspect)
        await resumed.rescan()
        assert await resumed.read(1) is None
        assert await resumed.read(2) == b"ready"

    await resumed.add(3, b"new")
    assert await resumed.read(1) == b"unavailable"
