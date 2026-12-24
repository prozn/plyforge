"""Training data: the Chunks workers upload, checked and appended to one file per run.

A Datagen run's Training data is `/data/training-data/<run id>.vf`, every accepted Chunk's
viriformat one after another, which is viriformat itself. The run's `data_bytes` says how
much of the file is committed. Bytes past that are a Chunk whose commit failed or has yet
to happen: they are never served, and they are cut off when the instance starts and before
the next Chunk is appended. Deleting the Training data, by hand or for the limits of
`plyforge.training_data_limits`, commits a `data_bytes` of 0 and then removes the file, so
one that a crash leaves behind goes the same way.
"""

import contextlib
import os
import shutil
import tempfile
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
from sqlalchemy import select

from plyforge import audit, datagen_batches, models, viriformat
from plyforge.file_store import MB, FileTooLarge, receive
from plyforge.problems import Problem
from plyforge_protocol import ProblemType, ReportReply

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator
    from datetime import datetime

    from anyio import AsyncFile
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.services import Services

# The largest upload of a Chunk: many times the most games one may hold, at about 600
# bytes each.
MAX_CHUNK_BYTES = 64 * MB
_READ_BYTES = MB
# The folder of the Training data files, under the instance's `/data`.
TRAINING_DATA = "training-data"


class TrainingDataLost(Exception):
    """A run's file is shorter than what was committed to it."""


class TrainingDataStore:
    """The Training data files under `root`, one per Datagen run."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.staging = root / ".staging"

    def path(self, run_id: int) -> Path:
        return self.root / f"{run_id}.vf"

    @contextlib.asynccontextmanager
    async def received(
        self, body: AsyncIterable[bytes], content_length: str | None
    ) -> AsyncGenerator[Path]:
        """An upload, in a file for the block as it arrived. Raises FileTooLarge for one
        over MAX_CHUNK_BYTES."""
        self.staging.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.staging, prefix="chunk-") as file:
            await receive(file, body, MAX_CHUNK_BYTES, content_length)
            yield Path(file.name)

    def append(self, run_id: int, committed: int, chunk: Path) -> int:
        """Write the file `chunk` after the first `committed` bytes of the run's, in place
        of whatever an uncommitted append left there, and return the new length, once it is
        on the disk. Hold the run's lock until that length is committed. Blocking."""
        path = self.path(run_id)
        if not self.holds(run_id, committed):
            raise TrainingDataLost(f"{path} is shorter than the {committed} bytes committed")
        path.touch()
        with path.open("r+b") as data, chunk.open("rb") as source:
            data.seek(committed)
            data.truncate()
            shutil.copyfileobj(source, data)
            data.flush()
            os.fsync(data.fileno())
            return data.tell()

    def cut_back(self, run_id: int, committed: int) -> bool:
        """Cut the run's file back to its first `committed` bytes, if it is longer, removing
        it if that leaves none. Returns whether it was. Blocking."""
        if self._size(run_id) <= committed:
            return False
        if not committed:
            self.remove(run_id)
            return True
        os.truncate(self.path(run_id), committed)
        return True

    def remove(self, run_id: int) -> None:
        """Delete the run's file, if it has one. A download under way still gets the rest of
        it. Blocking."""
        self.path(run_id).unlink(missing_ok=True)

    async def read(self, run_id: int, committed: int, part: range) -> AsyncIterator[bytes] | None:
        """The bytes in `part` of the run's file, or None when the file doesn't hold the
        `committed` bytes it should."""
        try:
            file = await anyio.open_file(self.path(run_id), "rb")
        except FileNotFoundError:
            return None
        if await file.seek(0, os.SEEK_END) < committed:
            await file.aclose()
            return None
        await file.seek(part.start)
        return _read_up_to(file, len(part))

    def holds(self, run_id: int, committed: int) -> bool:
        """Whether the run's file has all of its `committed` bytes. Blocking."""
        return self._size(run_id) >= committed

    def _size(self, run_id: int) -> int:
        try:
            return self.path(run_id).stat().st_size
        except FileNotFoundError:
            return 0


async def _read_up_to(file: AsyncFile[bytes], length: int) -> AsyncIterator[bytes]:
    async with file:
        while length and (content := await file.read(min(length, _READ_BYTES))):
            length -= len(content)
            yield content


def mark_deleted(run: models.DatagenRun, now: datetime) -> None:
    """Record that the ended run's Training data is deleted. The caller holds the run's lock,
    commits, and only then removes the file: a start removes one it doesn't get to."""
    run.data_bytes = 0
    run.data_deleted_at = now


def record_deletion(db: AsyncSession, run: models.DatagenRun, now: datetime) -> None:
    """`mark_deleted`, noting in the run's History that the instance did it."""
    audit.record_datagen_run_event(
        db,
        now,
        models.AuditAction.DATAGEN_RUN_TRAINING_DATA_DELETED,
        run,
        {"bytes": run.data_bytes},
    )
    mark_deleted(run, now)


async def forget_missing(db: AsyncSession, store: TrainingDataStore, now: datetime) -> list[int]:
    """Mark deleted the Training data that `store` doesn't hold, as after restoring a backup
    taken without it, and return its runs. One that was still going is cancelled first: its
    counts are of positions that are gone, so it can't go on towards its target."""
    run = models.DatagenRun
    rows = (await db.execute(select(run.id, run.data_bytes).where(run.data_bytes > 0))).all()
    gone = await anyio.to_thread.run_sync(
        lambda: [run_id for run_id, committed in rows if not store.holds(run_id, committed)]
    )
    lost = await db.scalars(
        select(run).where(run.id.in_(gone)).order_by(run.id).with_for_update(of=run)
    )
    for each in lost:
        if each.state not in models.CLOSED_STATES:
            await datagen_batches.end_run(db, each, models.TestState.CANCELLED, now)
            audit.record_datagen_run_event(
                db,
                now,
                models.AuditAction.DATAGEN_RUN_CANCELLED,
                each,
                {"reason": "training_data_not_restored"},
            )
            await db.flush()  # so the History has the cancellation before the deletion
        record_deletion(db, each, now)
    await db.commit()
    return gone


async def cut_back_uncommitted(db: AsyncSession, store: TrainingDataStore) -> int:
    """Cut every run's file back to its committed length, dropping a Chunk that a crash
    left there uncommitted, or the file of a run whose Training data was deleted. Returns
    how many were longer. It locks the runs: Postgres may still be finishing a commit of the
    process that crashed."""
    run = models.DatagenRun
    runs = (await db.execute(select(run.id, run.data_bytes).with_for_update())).all()
    cut = await anyio.to_thread.run_sync(
        lambda: sum(store.cut_back(run_id, committed) for run_id, committed in runs)
    )
    await db.commit()
    return cut


class ChunkRejected(Problem):
    """The Chunk fails the checks, so its worker is now Blocked from the run, unless the
    run has ended."""


async def record_chunk(  # noqa: PLR0913  # the Chunk, its upload and what records it
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    index: int,
    *,
    body: AsyncIterable[bytes],
    content_length: str | None,
) -> ReportReply:
    """Take a finished Chunk of the worker's Batch: check it, append it to the run's
    Training data and count it, all in one transaction, and finish the run once its
    positions reach the target. The reply is as for a report, whose lease it renews too.

    A Chunk already accepted is not appended again, whatever is sent. One whose lease ran
    out is refused, unless its Batch was still being played when the run finished: nobody
    plays it again, so work that was done by then is kept, until the run's Training data is
    deleted. One that fails the checks Blocks
    the worker from the run and raises ChunkRejected."""
    batch = await datagen_batches.batch_of(db, worker, batch_id)
    if index not in batch.chunks:
        raise Problem(
            HTTPStatus.NOT_FOUND,
            ProblemType.CHUNK_NOT_FOUND,
            f"The Batch was not leased Chunk {index}.",
        )
    run = await db.get_one(models.DatagenRun, batch.run_id)
    # Nothing is held while the body arrives.
    await db.commit()
    store = services.training_data
    try:
        async with store.received(body, content_length) as upload:
            positions = await anyio.to_thread.run_sync(_check, upload, run.games_per_chunk)
            batch, run, now = await datagen_batches.locked_batch(db, services, worker, batch_id)
            if await db.get(models.DatagenChunk, (run.id, index)) is None:
                await datagen_batches.check_leased(db, batch, run, now)
                committed = run.data_bytes
                length = await anyio.to_thread.run_sync(store.append, run.id, committed, upload)
                db.add(
                    models.DatagenChunk(
                        run_id=run.id,
                        index=index,
                        batch_id=batch.id,
                        positions=positions,
                        bytes=length - committed,
                        accepted_at=now,
                    )
                )
                batch.chunks_accepted += 1
                batch.positions += positions
                batch.reported_at = now
                run.chunks += 1
                run.games += run.games_per_chunk
                run.positions += positions
                run.data_bytes = length
                if run.state == models.TestState.PENDING:
                    # Paused and resumed before the worker heard of the pause: it is playing.
                    run.state = models.TestState.RUNNING
                if run.chunks == 1:
                    await services.webhooks.emit(
                        db, models.WebhookEventType.DATAGEN_RUN_STARTED, work=run
                    )
                await datagen_batches.finish_if_done(db, services, run, now)
            return await datagen_batches.commit_and_reply(db, worker, batch, run, now)
    except (viriformat.ViriformatError, FileTooLarge) as error:
        return await _refuse_unless_accepted(
            db, services, worker, batch_id, index=index, error=error
        )


async def _refuse_unless_accepted(  # noqa: PLR0913  # the Chunk, why, and what records it
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    *,
    index: int,
    error: viriformat.ViriformatError | FileTooLarge,
) -> ReportReply:
    """Block the worker from the run for a Chunk that failed the checks with `error`, and
    raise ChunkRejected. Replies as usual to one already accepted, whose upload was only
    sent again."""
    batch, run, now = await datagen_batches.locked_batch(db, services, worker, batch_id)
    if await db.get(models.DatagenChunk, (run.id, index)) is not None:
        return await datagen_batches.commit_and_reply(db, worker, batch, run, now)
    await datagen_batches.check_leased(db, batch, run, now)
    if run.state not in models.CLOSED_STATES:
        block = models.DatagenBlock(
            reason=models.DatagenBlockReason.CHUNK_INVALID, detail=f"Chunk {index}: {error}"
        )
        await datagen_batches.block_worker(db, services, worker, run, block, now=now)
    await db.commit()
    if isinstance(error, FileTooLarge):
        raise ChunkRejected(
            HTTPStatus.CONTENT_TOO_LARGE, ProblemType.CHUNK_TOO_LARGE, str(error)
        ) from error
    raise ChunkRejected(
        HTTPStatus.UNPROCESSABLE_CONTENT,
        ProblemType.CHUNK_INVALID,
        f"Send Chunk {index} as one whole viriformat file. {error}",
    ) from error


def _check(upload: Path, games: int) -> int:
    """The positions in an uploaded Chunk, once it is viriformat of just so many `games`.
    Blocking."""
    with upload.open("rb") as stream:
        counts = viriformat.count(stream)
    if counts.games != games:
        noun = "game" if counts.games == 1 else "games"
        raise viriformat.ViriformatError(
            f"It holds {counts.games} {noun}, not the Chunk's {games}."
        )
    return counts.positions
