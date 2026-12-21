"""Which Batches workers are playing now, how fast they play, and so when a test will
finish (ADR 0004)."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on

from plyforge import models
from plyforge.time_control import planned_pair_seconds
from plyforge_protocol import parse_pair_ranges

if TYPE_CHECKING:
    import uuid
    from collections.abc import Collection, Iterable
    from datetime import datetime

    from sqlalchemy import Select
    from sqlalchemy.ext.asyncio import AsyncSession


def finished_pairs(batch: models.Batch) -> int:
    return sum(len(pairs) for pairs in parse_pair_ranges(batch.finished))


def _newest() -> Select[models.Batch]:
    """Each worker's newest Batch, on any test: the only one it plays."""
    return (
        select(models.Batch)
        .order_by(models.Batch.worker_id, models.Batch.id.desc())
        .ext(distinct_on(models.Batch.worker_id))
    )


def _being_played(batch: models.Batch, now: datetime) -> bool:
    return now < batch.lease_expires_at and finished_pairs(batch) < batch.pair_count


async def batches_playing(
    db: AsyncSession,
    now: datetime,
    *,
    test_ids: Collection[int] | None = None,
    worker_ids: Collection[uuid.UUID] | None = None,
) -> list[models.Batch]:
    """The Batches being played now, of `test_ids` and by `worker_ids` when given: each
    worker's newest Batch, on any test, while its lease is live and it has pairs to
    finish. A worker that restarts or moves on leaves its older Batch for a newer one,
    so the older one no longer counts even while its lease is live."""
    # Only workers holding a live lease can be playing.
    live = select(models.Batch.worker_id).where(models.Batch.lease_expires_at > now)
    if test_ids is not None:
        live = live.where(models.Batch.test_id.in_(test_ids))
    if worker_ids is not None:
        live = live.where(models.Batch.worker_id.in_(worker_ids))
    newest = await db.scalars(_newest().where(models.Batch.worker_id.in_(live)))
    return [
        batch
        for batch in newest
        if _being_played(batch, now) and (test_ids is None or batch.test_id in test_ids)
    ]


async def current_test(db: AsyncSession, worker_id: uuid.UUID) -> int | None:
    """The test of the worker's newest Batch, which it may still be playing or have just
    finished; None before its first."""
    newest = await db.scalar(_newest().where(models.Batch.worker_id == worker_id))
    return None if newest is None else newest.test_id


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
