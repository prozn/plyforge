"""The worker's disk budget for pending PGNs, including after a restart."""

from pathlib import Path
from typing import TYPE_CHECKING

from plyforge_worker.pending import PendingPgns

if TYPE_CHECKING:
    from os import stat_result

    import pytest

INSTANCE = "https://plyforge.test"


def test_an_upload_too_large_to_fit_does_not_evict_the_backlog(tmp_path: Path) -> None:
    pending = PendingPgns(tmp_path, INSTANCE, limit=4)
    pending.add(1, b"fits")
    pending.add(2, b"too big")

    assert pending.read(1) == b"fits"
    assert pending.read(2) is None


def test_the_oldest_uploads_are_dropped_only_until_the_queue_fits(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pending = PendingPgns(tmp_path, INSTANCE, limit=8)
    pending.add(10, b"aa")
    pending.add(11, b"bbb")
    pending.add(12, b"ccc")
    assert pending.read(10) == b"aa"

    # Five more bytes require both of the first two uploads to go.
    pending.add(13, b"ddddd")
    assert "Batch 10" in caplog.text
    assert "Batch 11" in caplog.text

    resumed = PendingPgns(tmp_path, INSTANCE, limit=8)
    resumed.resume()
    oldest = resumed.oldest()
    assert oldest is not None
    assert resumed.read(oldest) == b"ccc"
    assert resumed.read(10) is None
    assert resumed.read(11) is None
    assert resumed.read(13) == b"ddddd"


def test_switching_instances_never_sends_one_instances_games_to_another(tmp_path: Path) -> None:
    pending = PendingPgns(tmp_path, INSTANCE)
    pending.add(1, b"private games")

    other = PendingPgns(tmp_path, "https://another.test")
    other.resume()
    assert other.oldest() is None
    other.add(1, b"other games")

    pending.resume()
    assert pending.read(1) == b"private games"


def test_a_failed_eviction_cannot_free_space_until_the_file_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = PendingPgns(tmp_path, INSTANCE, limit=4)
    pending.add(1, b"full")

    def refuse_delete(path: Path, *, missing_ok: bool = False) -> None:
        raise PermissionError(path)

    with monkeypatch.context() as disk:
        disk.setattr(Path, "unlink", refuse_delete)
        pending.add(2, b"lost")
        assert pending.read(2) is None

    # Once deletion works again, the worker can make room for the next Batch.
    pending.add(3, b"next")
    # Reopen with room for both files so startup eviction cannot mask a leak.
    resumed = PendingPgns(tmp_path, INSTANCE)
    resumed.resume()
    assert resumed.read(1) is None
    assert resumed.read(3) == b"next"


def test_one_unreadable_entry_does_not_strand_the_other_uploads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending = PendingPgns(tmp_path, INSTANCE)
    pending.add(1, b"unavailable")
    pending.add(2, b"ready")
    original_stat = Path.stat

    def inspect(path: Path, *, follow_symlinks: bool = True) -> stat_result:
        if path.name == "1.pgn.gz":
            raise PermissionError(path)
        return original_stat(path, follow_symlinks=follow_symlinks)

    resumed = PendingPgns(tmp_path, INSTANCE)
    with monkeypatch.context() as disk:
        disk.setattr(Path, "stat", inspect)
        disk.setattr(Path, "lstat", lambda path: inspect(path, follow_symlinks=False))
        resumed.resume()
        assert resumed.read(1) is None
        assert resumed.read(2) == b"ready"

    resumed.add(3, b"new")
    assert resumed.read(1) == b"unavailable"
