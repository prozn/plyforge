"""Which Batches workers are playing now, how fast they play, and so when a test or a
Datagen run will finish (ADR 0004)."""

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from plyforge import models
from plyforge.fairness import WorkId, WorkKind
from plyforge.time_control import planned_pair_seconds
from plyforge_protocol import parse_pair_ranges

if TYPE_CHECKING:
    import uuid
    from collections.abc import Collection, Iterable, Mapping, Sequence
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
    # Read afresh: the session may hold one as it was before another request's report.
    fresh = live.order_by(models.Batch.id).execution_options(populate_existing=True)
    batches = await db.scalars(fresh)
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
    fresh = playing.order_by(batch.id).execution_options(populate_existing=True)
    return list(await db.scalars(fresh))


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


@dataclass(frozen=True)
class Played:
    """What a worker has played of a test over every Batch it has had of it: the pairs it
    finished, and the slot-seconds from handing each Batch out to its latest report."""

    pairs: int = 0
    slot_seconds: float = 0.0


async def played(
    db: AsyncSession, test_ids: Collection[int], worker_ids: Collection[uuid.UUID]
) -> dict[tuple[int, uuid.UUID], Played]:
    """What each of the workers has played of each of the tests, by test and worker ID; a
    pair with no Batch is left out. Added up by the database, as a long test has thousands
    of Batches."""
    if not test_ids or not worker_ids:
        return {}
    batch = models.Batch
    seconds = func.extract("epoch", batch.reported_at - batch.created_at)
    rows = await db.execute(
        select(
            batch.test_id,
            batch.worker_id,
            # Two games a pair, as every report was checked to have.
            func.sum(batch.wins + batch.losses + batch.draws) / 2,
            func.coalesce(func.sum(batch.concurrency * seconds), 0),
        )
        .where(batch.test_id.in_(test_ids), batch.worker_id.in_(worker_ids))
        .group_by(batch.test_id, batch.worker_id)
    )
    return {
        (test_id, worker_id): Played(int(pairs), float(slot_seconds))
        for test_id, worker_id, pairs, slot_seconds in rows
    }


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


def worker_pace(test: models.Test, played: Played, slots: int) -> Pace:
    """The pace of a worker that has `played` so much of the test, to play on `slots`
    slots: starting from one round of pairs on the `slots` slots at the nominal pace of
    `planned_pair_seconds`. So its next Batch keeps the pace a slot of its last one
    showed, whatever slots that one had."""
    nominal = planned_pair_seconds(test.tc, test.reference_nps)
    return Pace(pairs=played.pairs + slots, slot_seconds=played.slot_seconds + slots * nominal)


@dataclass(frozen=True)
class Pool:
    """The Batches of one test being played now, and what their workers have played of it."""

    batches: Sequence[models.Batch] = ()
    played: Mapping[uuid.UUID, Played] = field(default_factory=dict)

    @property
    def workers(self) -> int:
        return len({batch.worker_id for batch in self.batches})

    def rate(self, test: models.Test) -> float:
        """The pairs a second its Batches add up to: each its worker's pace on its slots."""
        return sum(
            batch.concurrency
            * worker_pace(
                test, self.played.get(batch.worker_id, Played()), batch.concurrency
            ).per_slot
            for batch in self.batches
        )

    def eta_seconds(self, test: models.Test, remaining_pairs: float) -> float | None:
        """How long its Batches need for `remaining_pairs`; None when there are none."""
        rate = self.rate(test)
        return remaining_pairs / rate if rate > 0 else None


async def pools(db: AsyncSession, batches: Iterable[models.Batch]) -> dict[int, Pool]:
    """The Pool of each test with some of `batches`, those being played now, by test ID."""
    by_test: dict[int, list[models.Batch]] = {}
    for batch in batches:
        by_test.setdefault(batch.test_id, []).append(batch)
    workers = {batch.worker_id for playing in by_test.values() for batch in playing}
    each = await played(db, by_test.keys(), workers)
    return {
        test_id: Pool(
            playing,
            {worker_id: found for (of, worker_id), found in each.items() if of == test_id},
        )
        for test_id, playing in by_test.items()
    }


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
