"""The worker protocol (`/worker/...`), documented in the `plyforge_protocol` package.

It is kept out of the public OpenAPI schema and the generated client.
"""

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession

from plyforge import models
from plyforge.api.deps import CurrentWorker, CurrentWorkerToken, Db, ServicesDep, WorkerId
from plyforge.api.tests import publish_test
from plyforge.services import Services
from plyforge.workers import offer_batch, record_bench, record_failure, record_report, say_hello
from plyforge_protocol import (
    BatchOffer,
    BenchFailure,
    BenchReply,
    BenchReport,
    BuildFailure,
    Hello,
    Report,
    ReportReply,
    StopBatch,
    Welcome,
)

router = APIRouter(prefix="/worker", include_in_schema=False)


async def _publish_batch_test(db: AsyncSession, services: Services, batch_id: int) -> None:
    """Tell the event streams that the Batch's test changed. A Batch deleted with its
    test since the change committed has nothing to tell: the delete told them."""
    batch = await db.get(models.Batch, batch_id)
    if batch is not None:
        await publish_test(db, services, batch.test_id)


@router.post("/hello")
async def hello(
    body: Hello, token: CurrentWorkerToken, worker_id: WorkerId, db: Db, services: ServicesDep
) -> Welcome:
    welcome, unblocked = await say_hello(db, services, token, worker_id, body)
    for test_id in unblocked:
        await publish_test(db, services, test_id)
    return welcome


@router.post("/batch")
async def request_batch(worker: CurrentWorker, db: Db, services: ServicesDep) -> BatchOffer:
    offer = await offer_batch(db, services, worker)
    if offer.batch is not None:
        await publish_test(db, services, offer.batch.test_id)
    return offer


@router.post("/batch/{batch_id}/bench")
async def bench(
    batch_id: int,
    body: BenchReport | BenchFailure,
    worker: CurrentWorker,
    db: Db,
    services: ServicesDep,
) -> BenchReply:
    reply = await record_bench(db, services, worker, batch_id, body)
    await _publish_batch_test(db, services, batch_id)
    return reply


@router.post("/batch/{batch_id}/failure")
async def failure(
    batch_id: int, body: BuildFailure, worker: CurrentWorker, db: Db, services: ServicesDep
) -> StopBatch:
    reply = await record_failure(db, services, worker, batch_id, body)
    await _publish_batch_test(db, services, batch_id)
    return reply


@router.post("/batch/{batch_id}/report")
async def report(
    batch_id: int, body: Report, worker: CurrentWorker, db: Db, services: ServicesDep
) -> ReportReply:
    reply = await record_report(db, services, worker, batch_id, body)
    await _publish_batch_test(db, services, batch_id)
    return reply
