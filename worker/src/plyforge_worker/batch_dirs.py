"""The directory each Batch is played in, under the worker's home, which goes when the Batch
ends."""

import contextlib
import logging
import shutil
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

logger = logging.getLogger(__name__)


def _root(home: Path) -> Path:
    return home / "games"


def _remove(directory: Path) -> None:
    """Remove the directory, if it is there. One left behind only takes space, never a
    reason to stop."""

    def warn(_function: object, path: str, error: BaseException) -> None:
        if not isinstance(error, FileNotFoundError):
            logger.warning("Can't remove %s: %s", path, error)

    shutil.rmtree(directory, onexc=warn)


def clear_batch_dirs(home: Path) -> None:
    """Remove every Batch's directory in the worker's `home`, while none is played: those a
    worker killed mid-Batch left."""
    _remove(_root(home))


@contextlib.contextmanager
def batch_dir(home: Path, batch_id: int) -> Generator[Path]:
    """A fresh directory to play the Batch in, removed at the end of the block."""
    directory = _root(home) / str(batch_id)
    _remove(directory)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        yield directory
    finally:
        _remove(directory)
        # The last Lane to finish leaves no `games` behind.
        with contextlib.suppress(OSError):
            directory.parent.rmdir()
