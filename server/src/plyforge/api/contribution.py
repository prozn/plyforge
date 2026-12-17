"""Contribution: the games workers finished and the CPU time they spent, from each
Batch's latest report. The worker page, Leaderboard and user pages share these rules."""

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from plyforge import models

_SECONDS_PER_HOUR = 3600

# The games a Batch's latest report counts.
GAMES = models.Batch.wins + models.Batch.losses + models.Batch.draws


def contribution_by[K](key: InstrumentedAttribute[K], now: datetime) -> Select:
    """Reported Batches' games, all time and over the last 7 and 30 days, and their CPU
    seconds, grouped by `key`: a column of the Batch, its worker or its worker token.
    A group with no games in a window has None for it.

    CPU time is each Batch's games at once, times the threads one takes, times the time
    from handing it out to its latest report."""
    threads = models.Batch.concurrency * func.greatest(
        models.Test.dev_threads, models.Test.base_threads
    )
    seconds = func.extract("epoch", models.Batch.reported_at - models.Batch.created_at)
    return (
        select(
            key.label("key"),
            func.sum(GAMES).label("games"),
            func.sum(GAMES)
            .filter(models.Batch.reported_at > now - timedelta(days=7))
            .label("games_7d"),
            func.sum(GAMES)
            .filter(models.Batch.reported_at > now - timedelta(days=30))
            .label("games_30d"),
            func.sum(threads * seconds).label("cpu_seconds"),
        )
        .select_from(models.Batch)
        .join(models.Worker, models.Worker.id == models.Batch.worker_id)
        .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
        .join(models.Test, models.Test.id == models.Batch.test_id)
        .where(models.Batch.reported_at.is_not(None))
        .group_by(key)
    )


async def games_per_day(
    db: AsyncSession, now: datetime, days: int, *conditions: ColumnElement[bool]
) -> list[int]:
    """The games of reported Batches matching `conditions` on each of the last `days`
    days, oldest first, ending today (UTC), by the day of each Batch's latest report.
    `conditions` may name the Batch, its worker or its worker token."""
    first = now.astimezone(UTC).date() - timedelta(days=days - 1)
    day = func.date(func.timezone("UTC", models.Batch.reported_at))
    rows = await db.execute(
        select(day, func.sum(GAMES))
        .select_from(models.Batch)
        .join(models.Worker, models.Worker.id == models.Batch.worker_id)
        .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
        .where(models.Batch.reported_at >= datetime.combine(first, time(), UTC), *conditions)
        .group_by(day)
    )
    per_day = [0] * days
    for played_on, games in rows:
        index = (played_on - first).days
        if 0 <= index < days:
            per_day[index] = int(games)
    return per_day


def cpu_hours(seconds: Decimal | float | None) -> float:
    """CPU seconds as `contribution_by` sums them, None for none, in hours."""
    return float(seconds or 0) / _SECONDS_PER_HOUR
