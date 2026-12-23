"""Training data: the Chunks workers upload, checked and appended to one file per run.

A Datagen run's Training data is `/data/training-data/<run id>.vf`, every accepted Chunk's
viriformat one after another, which is viriformat itself. The run's `data_bytes` says how
much of the file is committed. Bytes past that are a Chunk whose commit failed or has yet
to happen: they are never served, and the next Chunk is written over them.
"""

import contextlib
import os
import shutil
import tempfile
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
from sqlalchemy import update

from plyforge import models, viriformat
from plyforge.file_store import MB, FileTooLarge, receive
from plyforge.problems import Problem
from plyforge.workers import LEASE, disabled_notice, mark_seen, no_such_batch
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
        if self._size(run_id) < committed:
            raise TrainingDataLost(f"{path} is shorter than the {committed} bytes committed")
        path.touch()
        with path.open("r+b") as data, chunk.open("rb") as source:
            data.seek(committed)
            data.truncate()
            shutil.copyfileobj(source, data)
            data.flush()
            os.fsync(data.fileno())
            return data.tell()

    async def read(self, run_id: int, length: int) -> AsyncIterator[bytes] | None:
        """The first `length` bytes of the run's file, or None when it doesn't hold them."""
        if await anyio.to_thread.run_sync(self._size, run_id) < length:
            return None
        return _read_up_to(await anyio.open_file(self.path(run_id), "rb"), length)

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


async def _locked_batch(
    db: AsyncSession, services: Services, worker: models.Worker, batch_id: int
) -> tuple[models.DatagenBatch, models.DatagenRun, datetime]:
    """The worker's Batch and its run, both locked, and now, whether or not its lease is
    live. The run is locked first and the worker read again after, as `workers_batch` does
    for a Test's: offers hold the run's lock while they decide which leases ran out."""
    batch = await _batch_of(db, worker, batch_id)
    run = await db.get_one(
        models.DatagenRun, batch.run_id, with_for_update=True, populate_existing=True
    )
    await db.refresh(batch, with_for_update=True)
    await db.refresh(worker)
    now = services.clock.now()
    mark_seen(worker, now)
    return batch, run, now


async def _batch_of(db: AsyncSession, worker: models.Worker, batch_id: int) -> models.DatagenBatch:
    batch = await db.get(models.DatagenBatch, batch_id)
    if batch is None or batch.worker_id != worker.id:
        raise no_such_batch()
    return batch


async def _refuse_expired(db: AsyncSession) -> Problem:
    """The refusal of a call whose lease ran out, once the call's stamp on the worker is
    committed: it tells a restart the instance was up after the lease ran out."""
    await db.commit()
    return Problem(
        HTTPStatus.GONE,
        ProblemType.LEASE_EXPIRED,
        "The Batch's lease ran out; its unfinished Chunks went back to the Datagen run.",
    )


async def _answer(
    db: AsyncSession,
    worker: models.Worker,
    batch: models.DatagenBatch,
    run: models.DatagenRun,
    now: datetime,
) -> ReportReply:
    """Commit, and tell the worker to go on, on a renewed lease, or to stop: because the run
    takes no more Chunks, the worker is disabled or the Batch's lease is over. A disabled
    worker's leases on the run end, so its Chunks go back."""
    disabled = await disabled_notice(db, worker)
    if disabled is not None:
        await _end_leases(db, run, now, worker)
    leased = now < batch.lease_expires_at
    going_on = leased and disabled is None and run.state in models.OPEN_STATES
    if going_on:
        batch.lease_expires_at = now + LEASE
    await db.commit()
    return ReportReply(
        action="continue" if going_on else "stop",
        lease_seconds=LEASE.total_seconds(),
        disabled=disabled,
    )


async def _end_leases(
    db: AsyncSession, run: models.DatagenRun, now: datetime, worker: models.Worker | None = None
) -> None:
    """End the live leases on the run, or only `worker`'s. The caller holds its lock."""
    batch = models.DatagenBatch
    live = [batch.run_id == run.id, batch.lease_expires_at > now]
    if worker is not None:
        live.append(batch.worker_id == worker.id)
    await db.execute(
        update(batch).where(*live).values(lease_expires_at=now, ended=models.BatchEnd.STOPPED)
    )


async def renew_lease(
    db: AsyncSession, services: Services, worker: models.Worker, batch_id: int
) -> ReportReply:
    """A report on a datagen Batch: it renews the lease, and its reply says whether to go
    on. Chunks count when they are uploaded, not here."""
    batch, run, now = await _locked_batch(db, services, worker, batch_id)
    if now >= batch.lease_expires_at and run.state not in models.CLOSED_STATES:
        raise await _refuse_expired(db)
    batch.reported_at = now
    return await _answer(db, worker, batch, run, now)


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

    A Chunk already accepted is not appended again. One whose lease ran out is refused,
    unless its Batch was still being played when the run finished: nobody plays it again,
    so work that was done by then is kept."""
    batch = await _batch_of(db, worker, batch_id)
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
            batch, run, now = await _locked_batch(db, services, worker, batch_id)
            if await db.get(models.DatagenChunk, (run.id, index)) is None:
                if now >= batch.lease_expires_at and not _in_flight(batch, run):
                    raise await _refuse_expired(db)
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
                batch.reported_at = now
                run.chunks += 1
                run.games += run.games_per_chunk
                run.positions += positions
                run.data_bytes = length
                await _finish_if_done(db, run, now)
            return await _answer(db, worker, batch, run, now)
    except viriformat.ViriformatError as error:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            ProblemType.CHUNK_INVALID,
            f"Send Chunk {index} as one whole viriformat file. {error}",
        ) from error
    except FileTooLarge as error:
        raise Problem(
            HTTPStatus.CONTENT_TOO_LARGE, ProblemType.CHUNK_TOO_LARGE, str(error)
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


def _in_flight(batch: models.DatagenBatch, run: models.DatagenRun) -> bool:
    """Whether the run finished while the Batch was being played: finishing ended its lease.
    One that ended before then, as a disabled worker's does, gave its Chunks back."""
    return run.finished_at is not None and batch.lease_expires_at >= run.finished_at


async def _finish_if_done(db: AsyncSession, run: models.DatagenRun, now: datetime) -> None:
    """Finish the run, ending its leases, once its counted positions reach the target."""
    if run.state in models.CLOSED_STATES or run.positions < run.target_positions:
        return
    run.state = models.TestState.FINISHED
    run.finished_at = now
    await _end_leases(db, run, now)
