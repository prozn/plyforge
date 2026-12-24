"""Contribution: the Test games workers finished and the CPU time they spent, on Datagen
runs too, from each Batch's latest report, and the positions they generated. The worker
page, Leaderboard and user pages share these rules."""

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import (
    ColumnElement,
    CompoundSelect,
    Extract,
    Select,
    func,
    literal,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from plyforge import models

_SECONDS_PER_HOUR = 3600

# The games a Test's Batch's latest report counts.
GAMES = models.Batch.wins + models.Batch.losses + models.Batch.draws


def _reported_batches() -> CompoundSelect:
    """Each reported Batch's worker, latest report, games and CPU seconds: the threads
    playing, times the time from handing it out to its latest report. A Test's Batch plays
    its concurrency of games at once, on the threads one takes; a Datagen run's, a Chunk on
    each thread, whose games don't count: they are quick, and would swamp the Tests'."""
    threads = models.Batch.concurrency * func.greatest(
        models.Test.dev_threads, models.Test.base_threads
    )
    datagen = models.DatagenBatch
    return union_all(
        select(
            models.Batch.worker_id,
            models.Batch.reported_at,
            GAMES.label("games"),
            (threads * _seconds(models.Batch)).label("cpu_seconds"),
        )
        .join(models.Test, models.Test.id == models.Batch.test_id)
        .where(models.Batch.reported_at.is_not(None)),
        select(
            datagen.worker_id,
            datagen.reported_at,
            literal(0),
            datagen.lane_threads * _seconds(datagen),
        ).where(datagen.reported_at.is_not(None)),
    )


def _seconds(batch: type[models.Batch | models.DatagenBatch]) -> Extract:
    return func.extract("epoch", batch.reported_at - batch.created_at)


def contribution_by[K](key: InstrumentedAttribute[K], now: datetime) -> Select:
    """The Test games of reported Batches, all time and over the last 7 and 30 days, and
    their CPU seconds, Datagen runs' included, grouped by `key`: a column of the worker or
    its worker token. A group with no Batches in a window has None for it."""
    batches = _reported_batches().subquery()
    games = func.sum(batches.c.games)
    return (
        select(
            key.label("key"),
            games.label("games"),
            games.filter(batches.c.reported_at > now - timedelta(days=7)).label("games_7d"),
            games.filter(batches.c.reported_at > now - timedelta(days=30)).label("games_30d"),
            func.sum(batches.c.cpu_seconds).label("cpu_seconds"),
        )
        .select_from(batches)
        .join(models.Worker, models.Worker.id == batches.c.worker_id)
        .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
        .group_by(key)
    )


async def positions_generated(db: AsyncSession, user_id: int) -> int:
    """The positions in the accepted Chunks that the member's workers played."""
    positions = await db.scalar(
        select(func.sum(models.DatagenChunk.positions))
        .join(models.DatagenBatch, models.DatagenBatch.id == models.DatagenChunk.batch_id)
        .join(models.Worker, models.Worker.id == models.DatagenBatch.worker_id)
        .join(models.WorkerToken, models.WorkerToken.id == models.Worker.token_id)
        .where(models.WorkerToken.user_id == user_id)
    )
    return positions or 0


async def games_per_day(
    db: AsyncSession, now: datetime, days: int, *conditions: ColumnElement[bool]
) -> list[int]:
    """The Test games of reported Batches matching `conditions` on each of the last `days`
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
