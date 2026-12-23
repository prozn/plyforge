"""Which Batches workers are playing now, how fast they play, and so when a test will
finish (ADR 0004)."""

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
    db: AsyncSession, now: datetime, *, worker_id: uuid.UUID | None = None
) -> list[models.DatagenBatch]:
    """The Datagen runs' Batches being played now, by the same rule as `batches_playing`,
    oldest first; only `worker_id`'s when given."""
    batch = models.DatagenBatch
    playing = select(batch).where(
        batch.lease_expires_at > now,
        ~batch.superseded,
        batch.chunks_accepted < func.cardinality(batch.chunks),
    )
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
