"""How fast the workers holding live Batches play, and so when a test will finish (ADR 0004)."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from plyforge.time_control import planned_pair_seconds
from plyforge_protocol import parse_pair_ranges

if TYPE_CHECKING:
    import uuid
    from collections.abc import Iterable
    from datetime import datetime

    from plyforge import models


def finished_pairs(batch: models.Batch) -> int:
    return sum(len(pairs) for pairs in parse_pair_ranges(batch.finished))


def playing(batches: Iterable[models.Batch], now: datetime) -> list[models.Batch]:
    """The Batches workers are playing now: each worker's newest leased Batch, while it
    has pairs to finish. A worker that restarts drops its older Batch for a new one,
    whose lease outlives it."""
    newest: dict[uuid.UUID, models.Batch] = {}
    for batch in batches:
        if now < batch.lease_expires_at:
            current = newest.get(batch.worker_id)
            if current is None or batch.id > current.id:
                newest[batch.worker_id] = batch
    return [batch for batch in newest.values() if finished_pairs(batch) < batch.pair_count]


def _elapsed(batch: models.Batch) -> float:
    """Seconds from handing the Batch out to its latest report."""
    if batch.reported_at is None:
        return 0.0
    return (batch.reported_at - batch.created_at).total_seconds()


@dataclass(frozen=True)
class Pace:
    """A worker's pace on a test as a gamma-Poisson estimate: `pairs` played in
    `seconds`, counting one round of pairs on every slot at the nominal pace."""

    pairs: float
    seconds: float

    @property
    def rate(self) -> float:
        """Pairs a second."""
        return self.pairs / self.seconds


def worker_pace(test: models.Test, worker_id: uuid.UUID, concurrency: int) -> Pace:
    """The worker's pace on the test on `concurrency` slots: its measured pace over every
    Batch it has had of the test, starting from one round of pairs on every slot at the
    nominal pace of `planned_pair_seconds`. So its next Batch keeps the pace its last one
    showed."""
    played = [b for b in test.batches if b.worker_id == worker_id]
    finished = sum(finished_pairs(b) for b in played)
    elapsed = sum(_elapsed(b) for b in played)
    nominal = planned_pair_seconds(test.tc, test.reference_nps)
    return Pace(pairs=finished + concurrency, seconds=elapsed + nominal)


def pool_rate(test: models.Test, now: datetime) -> float:
    """The pairs a second the workers playing the test add up to: each live Batch's
    worker at its pace on the Batch's slots."""
    return sum(
        worker_pace(test, batch.worker_id, batch.concurrency).rate
        for batch in playing(test.batches, now)
    )


def eta_seconds(test: models.Test, remaining_pairs: float, now: datetime) -> float | None:
    """How long the workers playing the test need for `remaining_pairs`; None when none is."""
    rate = pool_rate(test, now)
    if rate <= 0:
        return None
    return remaining_pairs / rate
