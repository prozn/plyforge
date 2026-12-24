"""A Datagen run's Chunks: the seed each is played from, which are free to lease and how
many a worker should take at once.

Chunks aren't stored until they are accepted. A run's are numbered from 0 with no end, and
a Chunk is free while it is neither accepted nor in a Batch whose lease is live, so one
that was lost goes out again under the same index, and so the same seed (ADR 0007).
"""

import hashlib
import math
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from plyforge import models

if TYPE_CHECKING:
    import uuid
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

# What one thread takes for one game, until a worker shows its own pace: mudskipper's, for
# which 250 games are about 5 minutes.
NOMINAL_GAME_SECONDS = 1.2
# The most Chunks in a Batch, unless the worker has more threads: a run of tiny Chunks
# would otherwise lease tens of thousands at once.
MAX_BATCH_CHUNKS = 4096


def seed(run_id: int, index: int) -> int:
    """The unsigned 64-bit seed the run's Chunk `index` is played from. Never change how it
    follows from them: a Chunk played again must give the same games."""
    digest = hashlib.sha256(f"datagen-run:{run_id}:chunk:{index}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


async def free_chunks(
    db: AsyncSession, run: models.DatagenRun, now: datetime, limit: int
) -> list[int]:
    """The indexes of the run's `limit` lowest free Chunks. Hold the run's lock."""
    batch, chunk = models.DatagenBatch, models.DatagenChunk
    live = batch.run_id == run.id, batch.lease_expires_at > now
    most_leased = await db.scalar(
        select(func.coalesce(func.sum(func.cardinality(batch.chunks)), 0)).where(*live)
    )
    # At most this many of the lowest are taken, so the free ones wanted are among these.
    last = run.chunks + (most_leased or 0) + limit - 1
    index = func.generate_series(0, last).column_valued("index")
    leased = select(func.unnest(batch.chunks)).where(*live)
    accepted = select(chunk.index).where(chunk.run_id == run.id)
    free = await db.scalars(
        select(index)
        .where(index.not_in(leased), index.not_in(accepted))
        .order_by(index)
        .limit(limit)
    )
    return list(free)


async def batch_chunks(
    db: AsyncSession,
    run: models.DatagenRun,
    worker_id: uuid.UUID,
    threads: int,
    batch_minutes: int,
) -> int:
    """How many Chunks the worker's `threads` threads play of the run in about
    `batch_minutes`, at least one each: at the pace its Batches of the run have shown,
    starting from one Chunk a thread at the nominal pace, as a Test's do."""
    batch = models.DatagenBatch
    seconds = func.extract("epoch", batch.reported_at - batch.created_at)
    played, thread_seconds = (
        await db.execute(
            select(
                func.coalesce(func.sum(batch.chunks_accepted), 0),
                func.coalesce(func.sum(batch.lane_threads * seconds), 0),
            ).where(
                batch.run_id == run.id,
                batch.worker_id == worker_id,
                batch.reported_at.is_not(None),
            )
        )
    ).one()
    finished = int(played) + threads
    spent = float(thread_seconds) + threads * run.games_per_chunk * NOMINAL_GAME_SECONDS
    # One division, so a pace that fills the Batch exactly isn't rounded a Chunk short.
    per_thread = max(1, math.floor(batch_minutes * 60 * finished / spent))
    return max(threads, min(threads * per_thread, MAX_BATCH_CHUNKS))
