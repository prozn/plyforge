"""What a worker tells the instance about a datagen Batch, apart from its Chunks
(`plyforge.training_data`): its engine's bench, reports that keep the lease alive, and
failures, which Block it from the Datagen run. And retrying such a Block, and ending a run.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING

from sqlalchemy import delete, update

from plyforge import audit, models
from plyforge.problems import Problem
from plyforge.workers import (
    LEASE,
    block_not_found,
    disabled_notice,
    mark_seen,
    no_such_batch,
    report_invalid,
)
from plyforge_protocol import (
    DatagenBench,
    DatagenFailure,
    FileFailure,
    ProblemType,
    ReportReply,
    StopBatch,
)

if TYPE_CHECKING:
    import uuid
    from datetime import datetime

    from pydantic import JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.audit import Auditor
    from plyforge.services import Services
    from plyforge_protocol import ReportAction


async def locked_batch(
    db: AsyncSession, services: Services, worker: models.Worker, batch_id: int
) -> tuple[models.DatagenBatch, models.DatagenRun, datetime]:
    """The worker's Batch and its run, both locked, and now, whether or not its lease is
    live. The run is locked first and the worker read again after, as `workers_batch` does
    for a Test's: offers hold the run's lock while they decide which leases ran out."""
    batch = await batch_of(db, worker, batch_id)
    run = await db.get_one(
        models.DatagenRun, batch.run_id, with_for_update=True, populate_existing=True
    )
    await db.refresh(batch, with_for_update=True)
    await db.refresh(worker)
    now = services.clock.now()
    mark_seen(worker, now)
    return batch, run, now


async def batch_of(db: AsyncSession, worker: models.Worker, batch_id: int) -> models.DatagenBatch:
    batch = await db.get(models.DatagenBatch, batch_id)
    if batch is None or batch.worker_id != worker.id:
        raise no_such_batch()
    return batch


def takes_in_flight(batch: models.DatagenBatch, run: models.DatagenRun) -> bool:
    """Whether the ended run still takes the Batch's Chunks: it does if the Batch was being
    played when it finished, which ended the lease. A lease that ended before then, as a
    disabled worker's does, gave its Chunks back. A run whose Training data was deleted
    takes none."""
    return (
        run.finished_at is not None
        and run.data_deleted_at is None
        and batch.lease_expires_at >= run.finished_at
    )


async def check_leased(
    db: AsyncSession, batch: models.DatagenBatch, run: models.DatagenRun, now: datetime
) -> None:
    """Refuse a call whose lease is over, unless the run still takes the Batch's Chunks
    (`takes_in_flight`). A lease on a run whose Training data was deleted is over whatever
    its time: a start may have extended one that ran out before a restore cancelled the run.
    The call's stamp on the worker is committed first: it tells a restart the instance was up
    after the lease ran out."""
    live = now < batch.lease_expires_at and run.data_deleted_at is None
    if live or takes_in_flight(batch, run):
        return
    await db.commit()
    raise Problem(
        HTTPStatus.GONE,
        ProblemType.LEASE_EXPIRED,
        "The Batch's lease is over; the Datagen run takes no more of its Chunks.",
    )


async def commit_and_reply(
    db: AsyncSession,
    worker: models.Worker,
    batch: models.DatagenBatch,
    run: models.DatagenRun,
    now: datetime,
) -> ReportReply:
    """Settle the Batch's lease, commit, and tell the worker what to do next."""
    disabled = await disabled_notice(db, worker)
    if disabled is None:
        action = await _settle_lease(db, worker, batch, run, now)
    else:
        # Its Chunks go back to the run.
        await end_leases(db, run, now, models.BatchEnd.STOPPED, worker)
        action = "stop"
    await db.commit()
    return ReportReply(
        action=action,
        lease_seconds=LEASE.total_seconds(),
        disabled=disabled,
    )


async def _settle_lease(
    db: AsyncSession,
    worker: models.Worker,
    batch: models.DatagenBatch,
    run: models.DatagenRun,
    now: datetime,
) -> ReportAction:
    """Renew the Batch's lease, or end the worker's leases on a paused run so its Chunks go
    back. Returns what the worker should do: go on; finish the Chunks it is playing, when the
    run finished meanwhile; or stop, because the run takes no more Chunks or the lease is
    over.

    A pending run with a live lease was paused and resumed before the worker heard of the
    pause, so it is running again."""
    if run.state == models.TestState.PAUSED:
        await end_leases(db, run, now, models.BatchEnd.STOPPED, worker)
    elif run.state in models.OPEN_STATES and now < batch.lease_expires_at:
        run.state = models.TestState.RUNNING
        batch.lease_expires_at = now + LEASE
        return "continue"
    elif run.state == models.TestState.FINISHED and takes_in_flight(batch, run):
        return "finish"
    return "stop"


async def end_leases(
    db: AsyncSession,
    run: models.DatagenRun,
    now: datetime,
    why: models.BatchEnd,
    worker: models.Worker | None = None,
) -> None:
    """End the live leases on the run, or only `worker`'s, noting why. The caller holds its
    lock."""
    batch = models.DatagenBatch
    live = [batch.run_id == run.id, batch.lease_expires_at > now]
    if worker is not None:
        live.append(batch.worker_id == worker.id)
    await db.execute(update(batch).where(*live).values(lease_expires_at=now, ended=why))


async def end_run(
    db: AsyncSession, run: models.DatagenRun, state: models.TestState, now: datetime
) -> None:
    """Close the run as `state`, ending its leases. The Chunks of the Batches being played
    are still taken (`takes_in_flight`). The caller holds the run's lock, and commits."""
    run.state = state
    run.pause_reason = None
    run.finished_at = now
    await end_leases(db, run, now, models.BatchEnd.STOPPED)


async def finish_if_done(
    db: AsyncSession, services: Services, run: models.DatagenRun, now: datetime
) -> None:
    """Finish the run once its counted positions reach the target, noting it in the run's
    History and telling webhooks. The caller holds the run's lock, and commits."""
    if run.state in models.CLOSED_STATES or run.positions < run.target_positions:
        return
    await end_run(db, run, models.TestState.FINISHED, now)
    audit.record_datagen_run_event(
        db, now, models.AuditAction.DATAGEN_RUN_FINISHED, run, {"positions": run.positions}
    )
    await services.webhooks.emit(db, models.WebhookEventType.DATAGEN_RUN_FINISHED, work=run)


async def renew_lease(
    db: AsyncSession, services: Services, worker: models.Worker, batch_id: int
) -> ReportReply:
    """A report on a datagen Batch: it renews the lease, and its reply says whether to go
    on. Chunks count when they are uploaded, not here."""
    batch, run, now = await locked_batch(db, services, worker, batch_id)
    await check_leased(db, batch, run, now)
    batch.reported_at = now
    return await commit_and_reply(db, worker, batch, run, now)


async def record_bench(
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    report: DatagenBench,
) -> ReportReply:
    """Check the engine's bench on each of the Batch's threads against the run's, and Block
    the worker from the run if one doesn't match. A run with no bench takes the first that
    is the same on every thread. How fast the bench ran never matters. The reply is as for a
    report, whose lease it renews too."""
    batch, run, now = await locked_batch(db, services, worker, batch_id)
    await check_leased(db, batch, run, now)
    nodes = report.bench.nodes
    if len(nodes) != batch.lane_threads:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            ProblemType.BENCH_INVALID,
            f"Bench the engine on all {batch.lane_threads} of the Batch's threads at once.",
        )
    if run.state in models.OPEN_STATES and await disabled_notice(db, worker) is None:
        expected = nodes[0] if run.bench is None else run.bench
        if set(nodes) == {expected}:
            run.bench = expected
        else:
            mismatch = models.DatagenBlock(
                reason=models.DatagenBlockReason.BENCH_MISMATCH,
                expected=run.bench,
                reported=list(nodes),
            )
            await block_worker(db, services, worker, run, mismatch, now=now)
            await db.refresh(batch)
    return await commit_and_reply(db, worker, batch, run, now)


_FAILED = {
    "build": models.DatagenBlockReason.BUILD_FAILED,
    "bench": models.DatagenBlockReason.BENCH_FAILED,
    "datagen": models.DatagenBlockReason.DATAGEN_FAILED,
}


async def record_failure(
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    failure: DatagenFailure | FileFailure,
) -> StopBatch:
    """Block the worker from the Batch's run, because its engine failed or it couldn't fetch
    or verify the run's Network. Its Chunks go back to the run for other workers.

    As for a test, this needs no live lease, and a paused run still Blocks the worker, but
    one that has ended doesn't."""
    _, run, now = await locked_batch(db, services, worker, batch_id)
    if isinstance(failure, FileFailure):
        if failure.file != run.network_sha256:
            raise report_invalid("The failed file is not one of the Batch's files.")
        block = models.DatagenBlock(
            reason=models.DatagenBlockReason.FILE_FAILED, file=failure.file, detail=failure.error
        )
    else:
        block = models.DatagenBlock(
            reason=_FAILED[failure.failed], detail=failure.error, log=failure.log
        )
    if run.state not in models.CLOSED_STATES:
        await block_worker(db, services, worker, run, block, now=now)
    await db.commit()
    return StopBatch()


async def block_worker(  # noqa: PLR0913  # the services, then what the Block is of
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    run: models.DatagenRun,
    block: models.DatagenBlock,
    *,
    now: datetime,
) -> None:
    """Block the worker from the run, noting it in the run's History, end its leases there
    and tell webhooks. One already Blocked, as when it sends a failure again, stays so for
    the first reason. The caller holds the run's lock, and commits."""
    new = await db.get(models.DatagenBlock, (run.id, worker.id)) is None
    if new:
        block.run_id, block.worker_id, block.created_at = run.id, worker.id, now
        db.add(block)
        details: dict[str, JsonValue] = {
            "worker_id": str(worker.id),
            "worker": worker.name,
            "reason": block.reason,
        }
        if block.reason == models.DatagenBlockReason.CHUNK_INVALID and block.detail is not None:
            # The instance's own words, unlike what a worker says went wrong.
            details["detail"] = block.detail
        audit.record_datagen_run_event(
            db,
            now,
            models.AuditAction.DATAGEN_RUN_WORKER_BLOCKED,
            run,
            details,
        )
    await end_leases(db, run, now, models.BatchEnd.BLOCKED, worker)
    if new:
        # After its leases end, so the event's snapshot doesn't count it as playing.
        await services.webhooks.emit(
            db,
            models.WebhookEventType.DATAGEN_RUN_PROBLEM,
            work=run,
            worker=worker,
            details={"reason": block.reason},
        )


async def retry_block(
    db: AsyncSession, auditor: Auditor, run: models.DatagenRun, worker_id: uuid.UUID
) -> None:
    """Clear the worker's Block from the run, so it may be given its Batches again, noting
    it in the run's History. The caller commits, then tells the event streams."""
    block = models.DatagenBlock
    cleared = await db.scalar(
        delete(block)
        .where(block.run_id == run.id, block.worker_id == worker_id)
        .returning(block.worker_id)
    )
    if cleared is None:
        raise block_not_found(worker_id, f"Datagen run {run.id}")
    worker = await db.get_one(models.Worker, worker_id)
    auditor.datagen_run_change(
        models.AuditAction.DATAGEN_RUN_WORKER_UNBLOCKED,
        run,
        details={"worker_id": str(worker.id), "worker": worker.name, "by": "retry"},
    )
