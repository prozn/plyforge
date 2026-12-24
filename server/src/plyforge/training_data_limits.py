"""The admin's limits on Training data: an age and a total size, both off by default, that
delete ended Datagen runs' Training data, the oldest first, and a cap on all of it that
pauses the runs still going instead. Those never lose any.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
from sqlalchemy import func, select

from plyforge import audit, models
from plyforge.file_store import MB, disk_space
from plyforge.problems import Problem
from plyforge.training_data import mark_deleted

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.services import Services

_LIMITS_LOCK = 0x504C5944  # "PLYD"


def default_cap_mb(data_dir: Path) -> int:
    """The cap an instance starts with: half the space free on the disk holding `data_dir`.
    Blocking."""
    return max(1, disk_space(data_dir).free_bytes // 2 // MB)


async def _take_turn(db: AsyncSession) -> models.InstanceSettings:
    """Wait for whoever else is applying the limits, or creating or resuming a run, to
    commit, and read the settings as they are then. Call it before locking any run."""
    await db.execute(select(func.pg_advisory_xact_lock(_LIMITS_LOCK)))
    return await db.get_one(models.InstanceSettings, 1, populate_existing=True)


async def at_cap(db: AsyncSession) -> bool:
    """Whether Training data has reached the cap. Until the transaction ends the limits
    aren't applied, so a run it creates or resumes is paused if a Chunk reaches the cap
    meanwhile."""
    settings = await _take_turn(db)
    total = await db.scalar(select(func.sum(models.DatagenRun.data_bytes)))
    return (total or 0) >= settings.training_data_cap_mb * MB


def cap_reached() -> Problem:
    return Problem(
        HTTPStatus.CONFLICT,
        "training-data-cap-reached",
        "The instance's Training data has reached its cap. Delete some Training data, or "
        "ask an admin to raise the cap, then resume the Datagen run.",
    )


async def apply(db: AsyncSession, services: Services) -> list[int]:
    """Delete the Training data the settings no longer keep: that of runs that ended longer
    ago than the age, then of those that ended first until the rest fits in the size. If
    what is left reaches the cap, pause every queued and running run. Returns the runs it
    changed, once that is committed and the files are gone."""
    settings = await _take_turn(db)
    now = services.clock.now()
    days, max_mb = settings.training_data_retention_days, settings.training_data_max_mb
    cutoff = None if days is None else now - timedelta(days=days)
    run = models.DatagenRun
    stored = (
        await db.execute(
            select(run.id, run.state, run.finished_at, run.data_bytes)
            .where(run.data_bytes > 0)
            .order_by(run.finished_at, run.id)
        )
    ).all()
    # Every run's Training data counts towards the size and the cap, running runs' too.
    total = sum(row.data_bytes for row in stored)
    doomed: list[int] = []
    for row in stored:
        if row.state not in models.CLOSED_STATES:
            continue
        too_old = cutoff is not None and row.finished_at <= cutoff
        too_much = max_mb is not None and total > max_mb * MB
        if not (too_old or too_much):
            break
        doomed.append(row.id)
        total -= row.data_bytes
    deleted = await _delete(db, services, doomed) if doomed else []
    reached = total >= settings.training_data_cap_mb * MB
    paused = await _pause_open_runs(db, services) if reached else []
    await db.commit()
    for run_id in deleted:
        await anyio.to_thread.run_sync(services.training_data.remove, run_id)
    return deleted + paused


async def _delete(db: AsyncSession, services: Services, run_ids: Collection[int]) -> list[int]:
    """Mark the Training data of the ended runs deleted, but for any whose was since they
    were listed. The caller commits, then removes the files."""
    now = services.clock.now()
    runs = await db.scalars(
        select(models.DatagenRun)
        .where(models.DatagenRun.id.in_(run_ids), models.DatagenRun.data_bytes > 0)
        .order_by(models.DatagenRun.id)
        .with_for_update(of=models.DatagenRun)
        .execution_options(populate_existing=True)
    )
    deleted = []
    for run in runs:
        audit.record_datagen_run_event(
            db,
            now,
            models.AuditAction.DATAGEN_RUN_TRAINING_DATA_DELETED,
            run,
            {"bytes": run.data_bytes},
        )
        mark_deleted(run, now)
        deleted.append(run.id)
    return deleted


async def _pause_open_runs(db: AsyncSession, services: Services) -> list[int]:
    """Pause the queued and running runs for the cap. Their workers stop as at any pause."""
    now = services.clock.now()
    runs = await db.scalars(
        select(models.DatagenRun)
        .where(models.DatagenRun.state.in_(models.OPEN_STATES))
        .order_by(models.DatagenRun.id)
        .with_for_update(of=models.DatagenRun)
        .execution_options(populate_existing=True)
    )
    paused = []
    for run in runs:
        pause(db, run, now)
        paused.append(run.id)
    return paused


def pause(db: AsyncSession, run: models.DatagenRun, now: datetime) -> None:
    """Pause the run for the cap, noting it in the run's History. The caller holds the run's
    lock, and commits."""
    run.state = models.TestState.PAUSED
    run.pause_reason = models.DatagenPauseReason.TRAINING_DATA_CAP
    audit.record_datagen_run_event(
        db, now, models.AuditAction.DATAGEN_RUN_PAUSED, run, {"reason": run.pause_reason}
    )
