"""The worker protocol (`/worker/...`), documented in the `plyforge_protocol` package.

It is kept out of the public OpenAPI schema and the generated client.
"""

from fastapi import APIRouter

from plyforge import models
from plyforge.api.deps import CurrentWorker, CurrentWorkerToken, Db, ServicesDep, WorkerId
from plyforge.api.tests import publish_test
from plyforge.workers import offer_batch, record_report, say_hello
from plyforge_protocol import BatchOffer, Hello, Report, ReportReply, Welcome

router = APIRouter(prefix="/worker", include_in_schema=False)


@router.post("/hello")
async def hello(
    body: Hello, token: CurrentWorkerToken, worker_id: WorkerId, db: Db, services: ServicesDep
) -> Welcome:
    return await say_hello(db, services, token, worker_id, body)


@router.post("/batch")
async def request_batch(worker: CurrentWorker, db: Db, services: ServicesDep) -> BatchOffer:
    offer = await offer_batch(db, services, worker)
    if offer.batch is not None:
        await publish_test(db, services, offer.batch.test_id)
    return offer


@router.post("/batch/{batch_id}/report")
async def report(
    batch_id: int, body: Report, worker: CurrentWorker, db: Db, services: ServicesDep
) -> ReportReply:
    reply = await record_report(db, services, worker, batch_id, body)
    batch = await db.get_one(models.Batch, batch_id)
    await publish_test(db, services, batch.test_id)
    return reply
