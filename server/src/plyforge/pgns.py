"""PGN storage: each Batch's games as its worker uploaded them, and their retention.

A test that saves PGNs gets one gzip PGN per Batch from its worker, holding the games of
the pairs it reported finished. `PgnStore` keeps them at
`/data/pgns/<test id>/<batch id>.pgn.gz`, each with a `PgnFile` row: the download and
the usage totals come from the rows. A download is the files concatenated in Batch
order, which is itself a valid gzip file, so nothing is compressed again.

Two admin settings, both off by default, bound what is kept: an age after a test
finished, and a total size. `prune` applies them to closed tests only, the oldest
first; a running test's PGNs are never pruned.
"""

import contextlib
import hashlib
import os
import shutil
import tempfile
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import IO, TYPE_CHECKING

import anyio
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError

from plyforge import audit, models
from plyforge.file_store import disk_usage
from plyforge.pace import finished_pairs
from plyforge.problems import Problem
from plyforge.workers import workers_batch
from plyforge_protocol import ProblemType
from plyforge_protocol.pgn import GAME_START

if TYPE_CHECKING:
    from collections.abc import (
        AsyncGenerator,
        AsyncIterable,
        AsyncIterator,
        Callable,
        Generator,
    )
    from contextlib import AbstractAsyncContextManager

    from anyio import AsyncFile
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.file_store import DiskUsage
    from plyforge.services import Services

MB = 1024 * 1024
# The largest PGN upload, and the most PGN text it may hold: far more than a Batch's
# games at any time control.
MAX_PGN_BYTES = 256 * MB
MAX_PGN_TEXT_BYTES = 4096 * MB
_CHUNK_BYTES = MB
_GAME_START = GAME_START.encode()
_PRUNE_LOCK = 0x504C5950  # "PLYP"


class PgnInvalid(Exception):
    """An upload that isn't a whole gzip file."""


class PgnTooLarge(Exception):
    """An upload over MAX_PGN_BYTES, or holding over MAX_PGN_TEXT_BYTES of text."""


@dataclass(frozen=True)
class Upload:
    """A staged upload: its file, size, SHA-256 and the games it holds."""

    path: Path
    bytes: int
    sha256: str
    games: int


class _GameCounter:
    """Counts the games in a gzip PGN as its compressed bytes arrive, checking that it
    is whole gzip: one member or several, as a concatenation of gzip files is."""

    def __init__(self) -> None:
        self._inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        self._in_member = False
        # The start of the line not yet ended: all a game count needs of it.
        self._line = b""
        self._text_bytes = 0
        self.games = 0

    def feed(self, chunk: bytes) -> None:
        """Count the games in the next compressed bytes, inflating at most a chunk of
        text at a time, so a small upload that inflates hugely never fills memory."""
        while chunk:
            self._in_member = True
            try:
                text = self._inflater.decompress(chunk, _CHUNK_BYTES)
            except zlib.error as error:
                raise PgnInvalid(str(error)) from error
            self._count(text)
            if not self._inflater.eof:
                chunk = self._inflater.unconsumed_tail
                continue
            self._in_member = False
            chunk = self._inflater.unused_data
            self._inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)

    def _count(self, text: bytes) -> None:
        self._text_bytes += len(text)
        if self._text_bytes > MAX_PGN_TEXT_BYTES:
            raise PgnTooLarge
        lines = (self._line + text).split(b"\n")
        self._line = lines.pop()[: len(_GAME_START)]
        self.games += sum(line.startswith(_GAME_START) for line in lines)

    def finish(self, size: int) -> None:
        """Check that the file ended where a gzip member ends."""
        if size == 0 or self._in_member:
            raise PgnInvalid("the gzip data is incomplete")
        self.games += self._line.startswith(_GAME_START)


class PgnStore:
    """The PGN files under `root`: one directory per test, one file per Batch."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.staging = root / ".staging"

    def path(self, test_id: int, batch_id: int) -> Path:
        return self.root / str(test_id) / f"{batch_id}.pgn.gz"

    @contextlib.asynccontextmanager
    async def staged(self, body: AsyncIterable[bytes]) -> AsyncGenerator[Upload]:
        """Stage an upload as it arrives, checking it is gzip and counting its games.
        The staged file is gone after the block unless `replacing` moved it."""
        self.staging.mkdir(parents=True, exist_ok=True)
        with self._scratch() as (path, file):
            digest = hashlib.sha256()
            counter = _GameCounter()
            size = 0
            async for chunk in body:
                size += len(chunk)
                if size > MAX_PGN_BYTES:
                    raise PgnTooLarge
                digest.update(chunk)
                # Off the event loop: inflating can take a while.
                await anyio.to_thread.run_sync(counter.feed, chunk)
                await anyio.to_thread.run_sync(file.write, chunk)
            counter.finish(size)
            file.flush()
            yield Upload(path, size, digest.hexdigest(), counter.games)

    @contextlib.contextmanager
    def _scratch(self) -> Generator[tuple[Path, IO[bytes]]]:
        with tempfile.NamedTemporaryFile(dir=self.staging, prefix="upload-", delete=False) as file:
            path = Path(file.name)
            try:
                yield path, file
            finally:
                path.unlink(missing_ok=True)

    @contextlib.asynccontextmanager
    async def replacing(
        self,
        upload: Upload,
        test_id: int,
        batch_id: int,
        settling: Callable[[], AbstractAsyncContextManager[bool]],
    ) -> AsyncGenerator[None]:
        """Put a staged upload in place of the Batch's file for the commit the block
        makes, so the file always matches its committed row. Any file it replaces is
        kept aside until the block ends. If the block fails, `settling()` locks the
        Batch again and says whether the file in place is the row's after all; if not,
        the kept file goes back before the lock is let go. Hold the Batch's lock."""
        target = self.path(test_id, batch_id)
        # Its own, since a failed commit lets go of the lock: another upload of the
        # Batch may keep a file aside meanwhile.
        kept = target.with_name(f"{target.name}.{upload.path.name}.kept")
        target.parent.mkdir(parents=True, exist_ok=True)
        replaced = target.is_file()
        if replaced:
            os.replace(target, kept)
        try:
            os.replace(upload.path, target)
        except BaseException:
            if replaced:
                os.replace(kept, target)
            raise
        try:
            yield
        except BaseException:
            # Even when the request is cancelled: the file must match the row.
            with anyio.CancelScope(shield=True):
                async with settling() as stays:
                    if not stays:
                        if replaced:
                            os.replace(kept, target)
                        else:
                            target.unlink(missing_ok=True)
            raise
        finally:
            kept.unlink(missing_ok=True)

    async def disk_usage(self, db: AsyncSession) -> DiskUsage:
        """The bytes of the Saved PGNs' files here, gzip-compressed, and the files no row
        names. PGN retention removes a file's row with it."""
        rows = await db.execute(select(models.PgnFile.test_id, models.PgnFile.batch_id))
        recorded = {self.path(test_id, batch_id) for test_id, batch_id in rows}
        return await anyio.to_thread.run_sync(disk_usage, self.root, recorded)

    def remove_test(self, test_id: int) -> None:
        shutil.rmtree(self.root / str(test_id), ignore_errors=True)

    async def concatenated(self, paths: list[Path]) -> AsyncIterator[bytes] | None:
        """The files at `paths` one after another, as one gzip file, or None when none of
        them is left. One deleted since it was listed is left out."""
        for index, path in enumerate(paths):
            if (first := await _opened(path)) is not None:
                return _chunks(first, paths[index + 1 :])
        return None


async def _opened(path: Path) -> AsyncFile[bytes] | None:
    try:
        return await anyio.open_file(path, "rb")
    except FileNotFoundError:
        return None


async def _chunks(first: AsyncFile[bytes], rest: list[Path]) -> AsyncIterator[bytes]:
    async for chunk in _read(first):
        yield chunk
    for path in rest:
        if (handle := await _opened(path)) is not None:
            async for chunk in _read(handle):
                yield chunk


async def _read(handle: AsyncFile[bytes]) -> AsyncIterator[bytes]:
    async with handle:
        while chunk := await handle.read(_CHUNK_BYTES):
            yield chunk


async def record_upload(
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    body: AsyncIterable[bytes],
) -> int:
    """Keep the worker's PGN of its Batch, replacing any it sent before. Returns the
    Batch's test. The Batch and its test are checked before the body is read, so no
    upload is stored for nothing, and again under their locks once it is."""
    store = services.pgns
    batch = await db.get(models.Batch, batch_id)
    if batch is None or batch.worker_id != worker.id:
        raise _no_batch()
    _check_takes_pgns(await db.get_one(models.Test, batch.test_id))
    _reported_pairs(batch)
    # Nothing is held while the body arrives.
    await db.commit()
    try:
        async with store.staged(body) as upload:
            batch, test, now = await workers_batch(db, services, worker, batch_id)
            _check_takes_pgns(test)
            if upload.games != (games := 2 * _reported_pairs(batch)):
                raise PgnInvalid(
                    f"it holds {upload.games} games, not the {games} of the reported pairs"
                )
            row = await db.get(models.PgnFile, batch.id) or models.PgnFile(
                batch_id=batch.id, test_id=test.id
            )
            before = row.sha256
            row.games, row.bytes, row.sha256, row.uploaded_at = (
                upload.games,
                upload.bytes,
                upload.sha256,
                now,
            )
            db.add(row)
            # Under the test's lock, so a prune or delete can't pass it by.
            async with store.replacing(
                upload,
                test.id,
                batch.id,
                settling=lambda: _settling(services, batch_id, before),
            ):
                await db.commit()
    except PgnInvalid as error:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            ProblemType.PGN_INVALID,
            f"Send the PGN as one gzip file: {error}.",
        ) from error
    except PgnTooLarge as error:
        raise Problem(
            HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            ProblemType.PGN_TOO_LARGE,
            f"A Batch's PGN may be at most {MAX_PGN_BYTES // MB} MB.",
        ) from error
    return test.id


@contextlib.asynccontextmanager
async def _settling(services: Services, batch_id: int, before: str | None) -> AsyncGenerator[bool]:
    """After a commit that raised, lock the Batch and say whether its row no longer
    holds the file `before` (None for no row): Postgres committed but the reply was
    lost, or another upload replaced it since. Either way the file in place is the
    row's. True when that can't be told: the worker sends the upload again, which puts
    both right. The lock holds until the block ends."""
    async with contextlib.AsyncExitStack() as stack:
        try:
            session = await stack.enter_async_context(services.database.session())
            await session.get(models.Batch, batch_id, with_for_update=True)
            row = await session.get(models.PgnFile, batch_id)
            changed = (None if row is None else row.sha256) != before
        except SQLAlchemyError, OSError:
            changed = True
        yield changed


def _no_batch() -> Problem:
    return Problem(
        HTTPStatus.NOT_FOUND, ProblemType.BATCH_NOT_FOUND, "This worker has no such Batch."
    )


def _reported_pairs(batch: models.Batch) -> int:
    """How many pairs the Batch's reports finished; refuse a PGN while there are none."""
    if not (pairs := finished_pairs(batch)):
        raise Problem(
            HTTPStatus.CONFLICT,
            ProblemType.PAIRS_NOT_REPORTED,
            "Report the Batch's finished pairs before sending their PGN.",
        )
    return pairs


def _check_takes_pgns(test: models.Test) -> None:
    """Refuse a PGN for a test that saves none, or whose PGNs retention deleted."""
    if test.pgns_deleted_at is not None:
        raise Problem(HTTPStatus.GONE, ProblemType.PGNS_DELETED, "The test's PGNs were deleted.")
    if not test.save_pgns:
        raise Problem(HTTPStatus.CONFLICT, ProblemType.PGNS_NOT_SAVED, "The test saves no PGNs.")


async def forget_missing(db: AsyncSession, store: PgnStore, now: datetime) -> list[int]:
    """Mark "PGNs deleted" the tests none of whose PGN files is in `store`, as after
    restoring a backup taken without them, and return them. A test missing only some
    keeps the rest: the download leaves out a file that isn't there."""
    rows = (await db.execute(select(models.PgnFile.test_id, models.PgnFile.batch_id))).all()
    paths: dict[int, list[Path]] = {}
    for test_id, batch_id in rows:
        paths.setdefault(test_id, []).append(store.path(test_id, batch_id))

    def missing() -> list[int]:
        return [test_id for test_id, files in paths.items() if not any(f.is_file() for f in files)]

    gone = await anyio.to_thread.run_sync(missing)
    if not gone:
        return []
    tests = await db.scalars(
        select(models.Test).where(models.Test.id.in_(gone)).order_by(models.Test.id)
    )
    for test in tests:
        test.pgns_deleted_at = now
        audit.record_test_event(db, now, models.AuditAction.TEST_PGNS_DELETED, test, {})
    await db.execute(delete(models.PgnFile).where(models.PgnFile.test_id.in_(gone)))
    await db.commit()
    return sorted(gone)


async def prune(db: AsyncSession, services: Services) -> list[int]:
    """Delete the PGNs the retention settings no longer keep, and return the tests they
    were deleted from. Only closed tests lose theirs: those finished longer ago than the
    age, then the oldest finished until the rest fit in the size."""
    # One prune at a time, so each sees what the last one left, and the settings as
    # they are once its turn comes.
    await db.execute(select(func.pg_advisory_xact_lock(_PRUNE_LOCK)))
    settings = await db.get_one(models.InstanceSettings, 1, populate_existing=True)
    if settings.pgn_retention_days is None and settings.pgn_max_mb is None:
        await db.commit()
        return []
    now = services.clock.now()
    total = select(func.coalesce(func.sum(models.PgnFile.bytes), 0)).scalar_subquery()
    sizes = (
        select(models.PgnFile.test_id, func.sum(models.PgnFile.bytes).label("bytes"))
        .group_by(models.PgnFile.test_id)
        .subquery()
    )
    rows = await db.execute(
        select(models.Test.id, models.Test.finished_at, sizes.c.bytes, total)
        .join(sizes, sizes.c.test_id == models.Test.id)
        .where(
            models.Test.state.in_(models.CLOSED_STATES),
            models.Test.finished_at.is_not(None),
            models.Test.pgns_deleted_at.is_(None),
        )
        .order_by(models.Test.finished_at, models.Test.id)
    )
    found = rows.all()
    closed = [(test_id, finished_at, int(size)) for test_id, finished_at, size, _ in found]
    doomed: list[int] = []
    if (days := settings.pgn_retention_days) is not None:
        cutoff = now - timedelta(days=days)
        doomed = [
            test_id
            for test_id, finished_at, _ in closed
            if finished_at is not None and finished_at <= cutoff
        ]
    if (cap := settings.pgn_max_mb) is not None:
        # Every test's PGNs count towards the size, running tests' too.
        left = int(found[0][3]) if found else 0
        left -= sum(size for test_id, _, size in closed if test_id in doomed)
        for test_id, _, size in closed:
            if left <= cap * MB:
                break
            if test_id not in doomed:
                doomed.append(test_id)
                left -= size
    if not doomed:
        await db.commit()
        return []
    tests = await db.scalars(
        select(models.Test)
        .where(
            models.Test.id.in_(doomed),
            # Still closed: one resumed since it was listed keeps its PGNs.
            models.Test.state.in_(models.CLOSED_STATES),
            models.Test.pgns_deleted_at.is_(None),
        )
        .order_by(models.Test.id)
        .with_for_update()
    )
    pruned = []
    for test in tests:
        test.pgns_deleted_at = now
        audit.record_test_event(db, now, models.AuditAction.TEST_PGNS_DELETED, test, {})
        pruned.append(test.id)
    await db.execute(delete(models.PgnFile).where(models.PgnFile.test_id.in_(pruned)))
    await db.commit()
    for test_id in pruned:
        await anyio.to_thread.run_sync(services.pgns.remove_test, test_id)
    return pruned
