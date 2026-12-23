"""Which Batches workers are playing now, how fast they play, and so when a test or a
Datagen run will finish (ADR 0004)."""

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from plyforge import models
from plyforge.fairness import WorkId, WorkKind
from plyforge.time_control import planned_pair_seconds
from plyforge_protocol import parse_pair_ranges

if TYPE_CHECKING:
    import uuid
    from collections.abc import Collection, Iterable
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession


def finished_pairs(batch: models.Batch) -> int:
    return sum(len(pairs) for pairs in parse_pair_ranges(batch.finished))


async def batches_playing(
    db: AsyncSession,
    now: datetime,
    *,
    test_ids: Collection[int] | None = None,
    worker_ids: Collection[uuid.UUID] | None = None,
) -> list[models.Batch]:
    """The Batches being played now, oldest first, of `test_ids` and by `worker_ids` when
    given: each worker's newest Batch on each of its Lanes, while its lease is live and
    it has pairs to finish. A worker that restarts or moves on leaves its older Batches
    for newer ones, which supersede them, so the older ones no longer count even while
    their leases are live."""
    live = select(models.Batch).where(models.Batch.lease_expires_at > now, ~models.Batch.superseded)
    if test_ids is not None:
        live = live.where(models.Batch.test_id.in_(test_ids))
    if worker_ids is not None:
        live = live.where(models.Batch.worker_id.in_(worker_ids))
    batches = await db.scalars(live.order_by(models.Batch.id))
    return [batch for batch in batches if finished_pairs(batch) < batch.pair_count]


async def datagen_batches_playing(
    db: AsyncSession,
    now: datetime,
    *,
    run_ids: Collection[int] | None = None,
    worker_id: uuid.UUID | None = None,
) -> list[models.DatagenBatch]:
    """The Datagen runs' Batches being played now, by the same rule as `batches_playing`,
    oldest first; only those of `run_ids` and `worker_id`'s when given."""
    batch = models.DatagenBatch
    playing = select(batch).where(
        batch.lease_expires_at > now,
        ~batch.superseded,
        batch.chunks_accepted < func.cardinality(batch.chunks),
    )
    if run_ids is not None:
        playing = playing.where(batch.run_id.in_(run_ids))
    if worker_id is not None:
        playing = playing.where(batch.worker_id == worker_id)
    return list(await db.scalars(playing.order_by(batch.id)))


async def current_work(db: AsyncSession, worker_id: uuid.UUID) -> WorkId | None:
    """The work of the worker's newest Batch of either kind, which it may still be playing
    or have just finished; None before its first."""
    newest: list[tuple[int, WorkId]] = []
    for kind, batch_id, work_id, played_by in (
        (WorkKind.TEST, models.Batch.id, models.Batch.test_id, models.Batch.worker_id),
        (
            WorkKind.DATAGEN,
            models.DatagenBatch.id,
            models.DatagenBatch.run_id,
            models.DatagenBatch.worker_id,
        ),
    ):
        row = (
            await db.execute(
                select(batch_id, work_id)
                .where(played_by == worker_id)
                .order_by(batch_id.desc())
                .limit(1)
            )
        ).first()
        if row is not None:
            newest.append((row[0], WorkId(kind, row[1])))
    # Batches of both kinds take their IDs from one sequence.
    return max(newest, key=lambda batch: batch[0])[1] if newest else None


def by_test(batches: Iterable[models.Batch]) -> dict[int, list[models.Batch]]:
    grouped: dict[int, list[models.Batch]] = {}
    for batch in batches:
        grouped.setdefault(batch.test_id, []).append(batch)
    return grouped


def _slot_seconds(batch: models.Batch) -> float:
    """Its slots times the seconds from handing it out to its latest report."""
    if batch.reported_at is None:
        return 0.0
    return batch.concurrency * (batch.reported_at - batch.created_at).total_seconds()


@dataclass(frozen=True)
class Pace:
    """A worker's pace on a test as a gamma-Poisson estimate: `pairs` played in
    `slot_seconds`, counting one round of pairs on every slot at the nominal pace."""

    pairs: float
    slot_seconds: float

    @property
    def per_slot(self) -> float:
        """Pairs a second on one slot."""
        return self.pairs / self.slot_seconds


def worker_pace(test: models.Test, worker_id: uuid.UUID, slots: int) -> Pace:
    """The worker's pace on the test, to play on `slots` slots: the pairs it finished
    over every Batch it has had of the test, over each Batch's slot-seconds, starting
    from one round of pairs on the `slots` slots at the nominal pace of
    `planned_pair_seconds`. So its next Batch keeps the pace a slot of its last one
    showed, whatever slots that one had."""
    played = [b for b in test.batches if b.worker_id == worker_id]
    finished = sum(finished_pairs(b) for b in played)
    slot_seconds = sum(_slot_seconds(b) for b in played)
    nominal = planned_pair_seconds(test.tc, test.reference_nps)
    return Pace(pairs=finished + slots, slot_seconds=slot_seconds + slots * nominal)


def batch_rate(test: models.Test, batch: models.Batch) -> float:
    """The pairs a second a Batch of the test being played adds: its worker at its pace
    on the Batch's slots."""
    return batch.concurrency * worker_pace(test, batch.worker_id, batch.concurrency).per_slot


def pool_rate(test: models.Test, playing: Iterable[models.Batch]) -> float:
    """The pairs a second the test's Batches being played add up to."""
    return sum(batch_rate(test, batch) for batch in playing)


def eta_seconds(
    test: models.Test, remaining_pairs: float, playing: Iterable[models.Batch]
) -> float | None:
    """How long the test's Batches being played need for `remaining_pairs`; None when
    none is."""
    rate = pool_rate(test, playing)
    if rate <= 0:
        return None
    return remaining_pairs / rate


# How many of a Datagen run's newest Batches with an accepted Chunk show its recent pace.
RECENT_BATCHES = 20


async def datagen_thread_rates(db: AsyncSession, run_ids: Collection[int]) -> dict[int, float]:
    """The Chunks a second one thread has lately played of each of the Datagen runs; a run
    with no accepted Chunk is left out.

    A Batch's threads play a Chunk each at a time, so one that has given in k Chunks on t
    threads is in its round k / t, rounded up, and each round took its share of the time to
    the latest Chunk. Counting Chunks alone would make a run look slow while the rest of a
    round is on its way."""
    batch, chunk = models.DatagenBatch, models.DatagenChunk
    numbered = (
        select(
            batch.id,
            func.row_number().over(partition_by=batch.run_id, order_by=batch.id.desc()).label("n"),
        )
        .where(batch.run_id.in_(run_ids), batch.chunks_accepted > 0)
        .subquery()
    )
    rows = await db.execute(
        select(
            batch.run_id,
            batch.lane_threads,
            batch.chunks_accepted,
            func.extract("epoch", func.max(chunk.accepted_at) - batch.created_at),
        )
        .join(numbered, numbered.c.id == batch.id)
        .join(chunk, chunk.batch_id == batch.id)
        .where(numbered.c.n <= RECENT_BATCHES)
        .group_by(batch.id)
    )
    played: dict[int, tuple[int, float]] = {}
    for run_id, threads, chunks, seconds in rows:
        thread_chunks, thread_seconds = played.get(run_id, (0, 0.0))
        rounds = math.ceil(chunks / threads)
        played[run_id] = (
            thread_chunks + threads * rounds,
            thread_seconds + threads * float(seconds),
        )
    return {run_id: chunks / seconds for run_id, (chunks, seconds) in played.items() if seconds > 0}


def datagen_eta_seconds(
    run: models.DatagenRun, chunks_per_thread_second: float | None, threads: int
) -> float | None:
    """How long the run's `threads` threads playing now need for the positions it still
    wants, at the positions a game has held so far; None when it can't tell."""
    if run.state != models.TestState.RUNNING or not run.positions or not run.games:
        return None
    if chunks_per_thread_second is None or not threads:
        return None
    games_per_second = threads * chunks_per_thread_second * run.games_per_chunk
    remaining_games = (run.target_positions - run.positions) * run.games / run.positions
    return remaining_games / games_per_second
