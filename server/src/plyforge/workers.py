"""The worker side of the instance: tokens, hello, handing out Batches and reports."""

import math
import re
import secrets
from datetime import datetime, timedelta
from http import HTTPStatus
from importlib.metadata import version
from typing import TYPE_CHECKING

from sqlalchemy import func, select, update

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
    format_pair_ranges,
    parse_pair_ranges,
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
# Moves each side is assumed to play in a game, to estimate how long a game takes.
MOVES_PER_SIDE = 60
_TIME_CONTROL = re.compile(r"^(?:(?P<moves>\d+)/)?(?P<base>[\d.]+)(?:\+(?P<inc>[\d.]+))?$")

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


def pair_seconds(tc: str) -> float:
    """About how long one game pair takes at a fastchess time control, with each side
    using its whole clock over `MOVES_PER_SIDE` moves."""
    match = _TIME_CONTROL.match(tc)
    if match is None:
        raise ValueError(f"not a time control: {tc}")
    base, inc = float(match["base"]), float(match["inc"] or 0)
    periods = MOVES_PER_SIDE / int(match["moves"]) if match["moves"] else 1
    per_side = base * periods + inc * MOVES_PER_SIDE
    return 2 * 2 * per_side  # two sides, two games


def pairs_per_slot(tc: str, batch_minutes: int) -> int:
    """The whole pairs one game slot plays in about `batch_minutes`; at least one."""
    return max(1, math.floor(batch_minutes * 60 / pair_seconds(tc)))


async def extend_leases_after_downtime(db: AsyncSession, services: Services) -> int:
    """Give every lease that ran out while the instance was down one more lease period.

    The instance was last up when it last heard from a worker: a live lease's worker
    reports well within the lease, and handing out or reporting on a Batch stamps the
    worker. Leases that ran out before then ran out while the instance was up; their
    workers had the chance to report and didn't. Returns how many leases were extended.
    """
    now = services.clock.now()
    last_up = await db.scalar(select(func.max(models.Worker.last_seen_at)))
    if last_up is None:
        return 0
    extended = await db.scalars(
        update(models.Batch)
        .where(models.Batch.lease_expires_at >= last_up, models.Batch.lease_expires_at < now)
        .values(lease_expires_at=now + LEASE)
        .returning(models.Batch.id)
    )
    count = len(extended.all())
    await db.commit()
    return count


def _build_spec(
    engine: models.Engine, profile: models.BuildProfile, ref: str, sha: str
) -> BuildSpec:
    return BuildSpec(
        engine=engine.slug, repo_url=engine.repo_url, ref=ref, sha=sha, build_dir=profile.build_dir
    )


def _batch_pairs(batch: models.Batch) -> range:
    return range(batch.pair_start, batch.pair_start + batch.pair_count)


def _pair_set(ranges: str) -> set[int]:
    return {n for pairs in parse_pair_ranges(ranges) for n in pairs}


def claimed_pairs(test: models.Test, now: datetime) -> list[range]:
    """The pairs no new Batch may take: every pair of a live lease, and the finished
    pairs of an expired one. The rest go to the next Batch."""
    claimed: list[range] = []
    for batch in test.batches:
        if now < batch.lease_expires_at:
            claimed.append(_batch_pairs(batch))
        else:
            claimed.extend(parse_pair_ranges(batch.finished))
    return claimed


def first_free_pairs(test: models.Test, now: datetime, limit: int) -> range | None:
    """Up to `limit` contiguous unclaimed pairs, lowest first, never past the test's end."""
    start, end = 0, test.pairs
    for pairs in sorted(claimed_pairs(test, now), key=lambda r: r.start):
        if pairs.start > start:
            end = pairs.start
            break
        start = max(start, pairs.stop)
    stop = min(end, test.pairs, start + limit)
    return range(start, stop) if start < stop else None


async def offer_batch(db: AsyncSession, services: Services, worker: models.Worker) -> BatchOffer:
    """Lease the worker the lowest free pairs of the oldest test that has some."""
    now = services.clock.now()
    worker.last_seen_at = now
    settings = await db.get_one(models.InstanceSettings, 1)
    concurrency = Capabilities.model_validate(worker.capabilities).threads
    test_ids = await db.scalars(
        select(models.Test.id)
        .where(models.Test.state.in_([models.TestState.PENDING, models.TestState.RUNNING]))
        .order_by(models.Test.id)
    )
    for test_id in test_ids.all():
        test = await db.scalar(
            select(models.Test)
            .where(models.Test.id == test_id)
            .with_for_update(skip_locked=True, of=models.Test)
        )
        if test is None:
            continue
        per_slot = pairs_per_slot(test.tc, settings.batch_minutes)
        pairs = first_free_pairs(test, now, concurrency * per_slot)
        if pairs is not None:
            batch = models.Batch(
                test_id=test.id,
                worker_id=worker.id,
                pair_start=pairs.start,
                pair_count=len(pairs),
                concurrency=concurrency,
                created_at=now,
                lease_expires_at=now + LEASE,
                pentanomial=[0] * 5,
                wins=0,
                losses=0,
                draws=0,
                endings={},
            )
            return await _lease(db, test, batch)
    await db.commit()
    return BatchOffer(retry_after=IDLE_RETRY_SECONDS * _random.uniform(0.8, 1.2))


async def _lease(db: AsyncSession, test: models.Test, batch: models.Batch) -> BatchOffer:
    db.add(batch)
    test.state = models.TestState.RUNNING
    await db.flush()
    offer = Batch(
        id=batch.id,
        test_id=test.id,
        pair_start=batch.pair_start,
        pair_count=batch.pair_count,
        opening_seed=test.opening_seed,
        concurrency=batch.concurrency,
        tc=test.tc,
        dev=_build_spec(test.dev_engine, test.dev_profile, test.dev_ref, test.dev_sha),
        base=_build_spec(test.base_engine, test.base_profile, test.base_ref, test.base_sha),
        lease_seconds=LEASE.total_seconds(),
    )
    await db.commit()
    return BatchOffer(batch=offer)


def _invalid(detail: str) -> Problem:
    return Problem(HTTPStatus.UNPROCESSABLE_CONTENT, ProblemType.REPORT_INVALID, detail)


def _finished_pairs(batch: models.Batch, report: Report) -> set[int]:
    """The report's finished pair numbers, once they fit the Batch and the counts."""
    finished = _pair_set(report.finished)
    if not finished <= set(_batch_pairs(batch)):
        raise _invalid("The report finishes pairs outside the Batch.")
    if sum(report.pentanomial) != len(finished):
        raise _invalid("The pentanomial counts a different number of pairs than finished.")
    if report.wins + report.losses + report.draws != 2 * len(finished):
        raise _invalid("The game counts are not two games for each finished pair.")
    if sum(report.endings.values()) > 2 * len(finished):
        raise _invalid("The report has more game endings than games.")
    return finished


async def record_report(
    db: AsyncSession,
    services: Services,
    worker: models.Worker,
    batch_id: int,
    report: Report,
) -> ReportReply:
    """Replace the Batch's totals with the cumulative report and finish the test when done.

    A report that finishes no pair the Batch didn't already have finished (a replay,
    or an older report arriving late) leaves the totals alone.
    """
    batch = await db.get(models.Batch, batch_id, with_for_update=True)
    if batch is None or batch.worker_id != worker.id:
        raise Problem(
            HTTPStatus.NOT_FOUND, ProblemType.BATCH_NOT_FOUND, "This worker has no such Batch."
        )
    # Offers hold the test's lock while they decide which leases ran out, so read the
    # clock only once holding it: a lease an offer already reissued stays expired.
    test = await db.get_one(models.Test, batch.test_id, with_for_update=True)
    now = services.clock.now()
    worker.last_seen_at = now
    if now >= batch.lease_expires_at:
        raise Problem(
            HTTPStatus.GONE,
            ProblemType.LEASE_EXPIRED,
            "The Batch's lease ran out; its unfinished pairs went back to the test.",
        )
    finished = _finished_pairs(batch, report)
    known = _pair_set(batch.finished)
    if known <= finished:
        batch.finished = format_pair_ranges(finished)
        batch.pentanomial = list(report.pentanomial)
        batch.wins, batch.losses, batch.draws = report.wins, report.losses, report.draws
        batch.endings = {str(k): v for k, v in report.endings.items()}
    elif not finished < known:  # neither older nor newer: the reports disagree
        raise _invalid("The report drops pairs that an earlier report finished.")
    batch.lease_expires_at = now + LEASE
    finished_pairs = sum(sum(b.pentanomial) for b in test.batches)
    if finished_pairs >= test.pairs and test.state != models.TestState.FINISHED:
        test.state = models.TestState.FINISHED
        test.finished_at = now
    action = "stop" if test.state == models.TestState.FINISHED else "continue"
    await db.commit()
    return ReportReply(action=action, lease_seconds=LEASE.total_seconds())
