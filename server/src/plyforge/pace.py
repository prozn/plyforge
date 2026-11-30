"""How fast the workers holding live Batches play, and so when a test will finish (ADR 0004)."""

from typing import TYPE_CHECKING

from plyforge.time_control import pair_seconds
from plyforge_protocol import parse_pair_ranges

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from plyforge import models


def finished_pairs(batch: models.Batch) -> int:
    return sum(len(pairs) for pairs in parse_pair_ranges(batch.finished))


def playing(batches: Iterable[models.Batch], now: datetime) -> list[models.Batch]:
    """The Batches a worker is playing now: leased, and with pairs still to finish."""
    return [
        batch
        for batch in batches
        if now < batch.lease_expires_at and finished_pairs(batch) < batch.pair_count
    ]


def _elapsed(batch: models.Batch) -> float:
    """Seconds from handing the Batch out to its latest report."""
    if batch.reported_at is None:
        return 0.0
    return (batch.reported_at - batch.created_at).total_seconds()


def pair_rate(batch: models.Batch, test: models.Test) -> float:
    """The pairs a second the Batch plays: its worker's measured pace over every Batch
    of the test, starting from one round of pairs on every slot at the nominal pace of
    `pair_seconds`. So a worker's next Batch keeps the pace its last one showed."""
    played = [b for b in test.batches if b.worker_id == batch.worker_id]
    finished = sum(finished_pairs(b) for b in played)
    elapsed = sum(_elapsed(b) for b in played)
    nominal = max(pair_seconds(test.tc), 1.0)
    return (finished + batch.concurrency) / (elapsed + nominal)


def pool_rate(test: models.Test, now: datetime) -> float:
    """The pairs a second the workers playing the test add up to."""
    return sum(pair_rate(batch, test) for batch in playing(test.batches, now))


def eta_seconds(test: models.Test, remaining_pairs: float, now: datetime) -> float | None:
    """How long the workers playing the test need for `remaining_pairs`; None when none is."""
    rate = pool_rate(test, now)
    if rate <= 0:
        return None
    return remaining_pairs / rate
