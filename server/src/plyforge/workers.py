"""The worker side of the instance: tokens, hello, handing out Batches and reports."""

import secrets
from datetime import timedelta
from http import HTTPStatus
from importlib.metadata import version
from typing import TYPE_CHECKING

from sqlalchemy import select

from plyforge import models
from plyforge.problems import Problem
from plyforge.security import keyed_hash, new_token
from plyforge_protocol import (
    PROTOCOL_VERSION,
    WORKER_TOKEN_PREFIX,
    Batch,
    BatchOffer,
    BuildSpec,
    Capabilities,
    Hello,
    ProblemType,
    Report,
    ReportReply,
    Welcome,
)

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.services import Services

SERVER_VERSION = version("plyforge")
# A Batch's lease lasts this long after it is handed out or last reported on.
LEASE = timedelta(minutes=5)
# How long an idle worker waits before asking for work again, before jitter.
IDLE_RETRY_SECONDS = 30.0
# Pairs per game slot in a Batch. Batches are sized from the TC in a later ticket.
PAIRS_PER_SLOT = 8

_random = secrets.SystemRandom()


def new_worker_token() -> str:
    return WORKER_TOKEN_PREFIX + new_token()


def worker_token_hash(services: Services, token: str) -> bytes:
    return keyed_hash(services.session_secret, token)


async def say_hello(
    db: AsyncSession,
    services: Services,
    token: models.WorkerToken,
    worker_id: uuid.UUID,
    hello: Hello,
) -> Welcome:
    """Record the worker, creating it the first time its UUID is seen."""
    now = services.clock.now()
    worker = await db.get(models.Worker, worker_id)
    if worker is None:
        worker = models.Worker(id=worker_id, created_at=now)
        db.add(worker)
    worker.name = hello.name
    worker.token_id = token.id
    worker.version = hello.version
    worker.capabilities = hello.capabilities.model_dump(mode="json")
    worker.last_seen_at = now
    await db.commit()
    return Welcome(
        server_version=SERVER_VERSION,
        protocol_version=PROTOCOL_VERSION,
        retry_after=IDLE_RETRY_SECONDS,
    )


def _build_spec(
    engine: models.Engine, profile: models.BuildProfile, ref: str, sha: str
) -> BuildSpec:
    return BuildSpec(
        engine=engine.slug, repo_url=engine.repo_url, ref=ref, sha=sha, build_dir=profile.build_dir
    )


async def offer_batch(db: AsyncSession, services: Services, worker: models.Worker) -> BatchOffer:
    """Lease the worker the next pairs of the oldest test that still needs some."""
    now = services.clock.now()
    worker.last_seen_at = now
    test = await db.scalar(
        select(models.Test)
        .where(
            models.Test.state.in_([models.TestState.PENDING, models.TestState.RUNNING]),
            models.Test.next_pair < models.Test.pairs,
        )
        .order_by(models.Test.id)
        .limit(1)
        .with_for_update(skip_locked=True, of=models.Test)
    )
    if test is None:
        await db.commit()
        return BatchOffer(retry_after=IDLE_RETRY_SECONDS * _random.uniform(0.8, 1.2))
    concurrency = Capabilities.model_validate(worker.capabilities).threads
    count = min(test.pairs - test.next_pair, concurrency * PAIRS_PER_SLOT)
    batch = models.Batch(
        test_id=test.id,
        worker_id=worker.id,
        pair_start=test.next_pair,
        pair_count=count,
        concurrency=concurrency,
        created_at=now,
        lease_expires_at=now + LEASE,
        pentanomial=[0] * 5,
        wins=0,
        losses=0,
        draws=0,
        endings={},
    )
    db.add(batch)
    test.next_pair += count
    test.state = models.TestState.RUNNING
    await db.flush()
    offer = Batch(
        id=batch.id,
        test_id=test.id,
        pair_start=batch.pair_start,
        pair_count=count,
        concurrency=concurrency,
        tc=test.tc,
        dev=_build_spec(test.dev_engine, test.dev_profile, test.dev_ref, test.dev_sha),
        base=_build_spec(test.base_engine, test.base_profile, test.base_ref, test.base_sha),
        lease_seconds=LEASE.total_seconds(),
    )
    await db.commit()
    return BatchOffer(batch=offer)


async def record_report(
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    report: Report,
) -> ReportReply:
    """Replace the Batch's totals with the cumulative report and finish the test when done."""
    now = services.clock.now()
    worker.last_seen_at = now
    batch = await db.get(models.Batch, batch_id, with_for_update=True)
    if batch is None or batch.worker_id != worker.id:
        raise Problem(
            HTTPStatus.NOT_FOUND, ProblemType.BATCH_NOT_FOUND, "This worker has no such Batch."
        )
    if sum(report.pentanomial) > batch.pair_count:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            ProblemType.REPORT_INVALID,
            f"The report holds more pairs than the Batch's {batch.pair_count}.",
        )
    test = await db.get_one(models.Test, batch.test_id, with_for_update=True)
    batch.pentanomial = list(report.pentanomial)
    batch.wins, batch.losses, batch.draws = report.wins, report.losses, report.draws
    batch.endings = {str(k): v for k, v in report.endings.items()}
    batch.lease_expires_at = now + LEASE
    finished_pairs = sum(sum(b.pentanomial) for b in test.batches)
    if finished_pairs >= test.pairs and test.state != models.TestState.FINISHED:
        test.state = models.TestState.FINISHED
        test.finished_at = now
    action = "stop" if test.state == models.TestState.FINISHED else "continue"
    await db.commit()
    return ReportReply(action=action, lease_seconds=LEASE.total_seconds())
