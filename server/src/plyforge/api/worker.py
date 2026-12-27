"""The worker protocol (`/worker/...`), documented in the `plyforge_protocol` package.

It is kept out of the public OpenAPI schema and the generated client.
"""

import re
import zlib
from collections.abc import AsyncIterator
from http import HTTPStatus
from pathlib import Path as FilePath
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from plyforge import datagen_batches, models
from plyforge.api.datagen_runs import apply_training_data_limits, publish_datagen_run
from plyforge.api.deps import (
    CurrentWorker,
    CurrentWorkerToken,
    Db,
    ServicesDep,
    WorkerId,
    check_worker,
)
from plyforge.api.tests import prune_pgns, publish_test
from plyforge.api.worker_views import publish_worker
from plyforge.fairness import WorkId, WorkKind
from plyforge.file_store import live_file
from plyforge.pgns import record_upload
from plyforge.problems import Problem
from plyforge.services import Services
from plyforge.training_data import ChunkRejected, record_chunk
from plyforge.workers import (
    SERVER_VERSION,
    offer_batch,
    record_bench,
    record_failure,
    record_report,
    report_invalid,
    say_hello,
)
from plyforge_protocol import (
    FILE_SIZE_HEADER,
    SERVER_VERSION_HEADER,
    SHA256_PATTERN,
    Batch,
    BatchOffer,
    BatchRequest,
    BenchFailure,
    BenchReply,
    BenchReport,
    DatagenBench,
    DatagenFailure,
    DatagenReport,
    Failure,
    FileFailure,
    Hello,
    ProblemType,
    Report,
    ReportReply,
    StopBatch,
    Welcome,
)

router = APIRouter(prefix="/worker", include_in_schema=False)


class ServerVersionMiddleware:
    """Put the instance's version on every reply to a `/worker` call, problem details
    included, so a worker sees an upgrade on its next call, and one refused with
    `upgrade-required` still learns the version to relaunch as."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(router.prefix + "/"):
            await self.app(scope, receive, send)
            return

        async def send_with_version(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[SERVER_VERSION_HEADER] = SERVER_VERSION
            await send(message)

        await self.app(scope, receive, send_with_version)


# How much of a file is read, and gzip-compressed, at a time.
_CHUNK_BYTES = 1024 * 1024
# Fast, and still small for plain-text Books.
_GZIP_LEVEL = 5


async def _publish_batch_test(db: AsyncSession, services: Services, batch_id: int) -> None:
    """Tell the event streams that the Batch's test changed. A Batch deleted with its
    test since the change committed has nothing to tell: the delete told them."""
    batch = await db.get(models.Batch, batch_id)
    if batch is not None:
        await publish_test(db, services, batch.test_id)


async def _publish_work(db: AsyncSession, services: Services, work: WorkId) -> None:
    """Tell the event streams that the test or Datagen run changed."""
    if work.kind == WorkKind.TEST:
        await publish_test(db, services, work.id)
    else:
        await publish_datagen_run(db, services, work.id)


async def _publish_batch_run(db: AsyncSession, services: Services, batch_id: int) -> None:
    """Tell the event streams that the datagen Batch's run changed."""
    batch = await db.get_one(models.DatagenBatch, batch_id)
    await publish_datagen_run(db, services, batch.run_id)


async def _check_kind(
    db: AsyncSession, worker: models.Worker, batch_id: int, *, datagen: bool
) -> None:
    """Refuse a message for a `datagen` Batch about one of the worker's Batches of a test,
    or the other way round. Another worker's Batch is refused later, as one that doesn't
    exist is."""
    mistaken = await db.get(models.Batch if datagen else models.DatagenBatch, batch_id)
    if mistaken is not None and mistaken.worker_id == worker.id:
        raise report_invalid(
            "The message is for the other kind of Batch: a test's or a Datagen run's."
        )


@router.post("/hello")
async def hello(
    body: Hello, token: CurrentWorkerToken, worker_id: WorkerId, db: Db, services: ServicesDep
) -> Welcome:
    welcome, unblocked = await say_hello(db, services, token, worker_id, body)
    for work in unblocked:
        await _publish_work(db, services, work)
    publish_worker(services, worker_id)
    return welcome


@router.post("/batch")
async def request_batch(
    body: BatchRequest, worker: CurrentWorker, db: Db, services: ServicesDep
) -> BatchOffer:
    offer = await offer_batch(db, services, worker, body)
    if isinstance(offer.batch, Batch):
        await publish_test(db, services, offer.batch.test_id)
    elif offer.batch is not None:
        await publish_datagen_run(db, services, offer.batch.run_id)
    return offer


@router.post("/batch/{batch_id}/bench")
async def bench(
    batch_id: int,
    body: BenchReport | BenchFailure | DatagenBench,
    worker: CurrentWorker,
    db: Db,
    services: ServicesDep,
) -> BenchReply | ReportReply:
    await _check_kind(db, worker, batch_id, datagen=isinstance(body, DatagenBench))
    if isinstance(body, DatagenBench):
        told = await datagen_batches.record_bench(db, services, worker, batch_id, body)
        await _publish_batch_run(db, services, batch_id)
        return told
    reply = await record_bench(db, services, worker, batch_id, body)
    await _publish_batch_test(db, services, batch_id)
    return reply


@router.post("/batch/{batch_id}/failure")
async def failure(
    batch_id: int,
    body: Failure,
    worker: CurrentWorker,
    db: Db,
    services: ServicesDep,
) -> StopBatch:
    datagen = isinstance(body, DatagenFailure) or (
        isinstance(body, FileFailure) and await db.get(models.DatagenBatch, batch_id) is not None
    )
    await _check_kind(db, worker, batch_id, datagen=datagen)
    if isinstance(body, DatagenFailure) or (datagen and isinstance(body, FileFailure)):
        stop = await datagen_batches.record_failure(db, services, worker, batch_id, body)
        await _publish_batch_run(db, services, batch_id)
        return stop
    reply = await record_failure(db, services, worker, batch_id, body)
    await _publish_batch_test(db, services, batch_id)
    return reply


@router.post("/batch/{batch_id}/report")
async def report(
    batch_id: int,
    body: Report | DatagenReport,
    worker: CurrentWorker,
    db: Db,
    services: ServicesDep,
) -> ReportReply:
    await _check_kind(db, worker, batch_id, datagen=isinstance(body, DatagenReport))
    if isinstance(body, DatagenReport):
        told = await datagen_batches.renew_lease(db, services, worker, batch_id)
        await _publish_batch_run(db, services, batch_id)
        return told
    reply = await record_report(db, services, worker, batch_id, body)
    await _publish_batch_test(db, services, batch_id)
    return reply


@router.put("/batch/{batch_id}/pgn", status_code=HTTPStatus.NO_CONTENT)
async def upload_pgn(
    batch_id: int, request: Request, worker: CurrentWorker, db: Db, services: ServicesDep
) -> None:
    """The games of the pairs the Batch's final report finished, as one gzip PGN. The
    retention settings then apply, as the PGNs grew."""
    test_id = await record_upload(db, services, worker, batch_id, request.stream())
    await publish_test(db, services, test_id)
    await prune_pgns(db, services)


@router.put("/batch/{batch_id}/chunks/{index}")
async def upload_chunk(  # noqa: PLR0913  # the request and its dependencies
    *,
    batch_id: int,
    index: int,
    request: Request,
    worker: CurrentWorker,
    db: Db,
    services: ServicesDep,
) -> ReportReply:
    """A finished Chunk of a datagen Batch, as one viriformat file. The limits on Training
    data then apply, as it grew."""
    try:
        reply = await record_chunk(
            db,
            services,
            worker,
            batch_id,
            index,
            body=request.stream(),
            content_length=request.headers.get("content-length"),
        )
    except ChunkRejected:  # which Blocked the worker
        await _publish_batch_run(db, services, batch_id)
        raise
    await _publish_batch_run(db, services, batch_id)
    await apply_training_data_limits(db, services)
    return reply


async def _stored_file(db: AsyncSession, services: Services, sha256: str) -> FilePath:
    """Where the instance keeps the live Book's or Network's file named `sha256`."""
    path = await live_file(db, services.worker_files, sha256)
    if path is None:
        raise Problem(
            HTTPStatus.NOT_FOUND, ProblemType.FILE_NOT_FOUND, "The instance holds no such file."
        )
    return path


def _accepts_gzip(request: Request) -> bool:
    """Whether `Accept-Encoding` takes gzip: listed with no `q`, or a `q` above 0."""
    for part in request.headers.get("accept-encoding", "").split(","):
        coding, *params = (piece.strip().lower() for piece in part.split(";"))
        if coding != "gzip":
            continue
        weights = [p.removeprefix("q=") for p in params if p.startswith("q=")]
        try:
            return not weights or float(weights[0]) > 0
        except ValueError:
            return False
    return False


async def _gzipped(path: FilePath) -> AsyncIterator[bytes]:
    compressor = zlib.compressobj(_GZIP_LEVEL, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    async with await anyio.open_file(path, "rb") as file:
        while chunk := await file.read(_CHUNK_BYTES):
            if compressed := await anyio.to_thread.run_sync(compressor.compress, chunk):
                yield compressed
    yield compressor.flush()


_RANGE = re.compile(r"^bytes=(?P<start>\d+)-(?P<end>\d*)$")


def _check_range(header: str, size: int) -> None:
    """Refuse, as problem details, a `Range` that isn't one range of bytes starting
    inside the file: the only kind a worker asks for."""
    match = _RANGE.match(header.strip())
    start = int(match["start"]) if match else size
    end = match["end"] if match else ""
    if start >= size or (end and int(end) < start):
        raise Problem(
            HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE,
            ProblemType.RANGE_NOT_SATISFIABLE,
            f"Ask for one range of bytes, such as bytes=0-, inside the file's {size} bytes.",
            headers={"Content-Range": f"bytes */{size}", FILE_SIZE_HEADER: str(size)},
        )


@router.get("/files/{sha256}", dependencies=[Depends(check_worker)])
async def download_file(
    sha256: Annotated[str, Path(pattern=SHA256_PATTERN)],
    request: Request,
    db: Db,
    services: ServicesDep,
) -> Response:
    """A file a Batch needs, by SHA-256. A `Range` request gets those bytes of the file
    itself, never gzip-encoded, so offsets always count the file's own bytes; a whole
    file is gzip-encoded for a worker that accepts it."""
    path = await _stored_file(db, services, sha256)
    # The session stays open until the reply is sent, which may take minutes: release its
    # connection now.
    await db.commit()
    size = path.stat().st_size
    headers = {
        "Accept-Ranges": "bytes",
        "ETag": f'"{sha256}"',
        "Vary": "Accept-Encoding",
        FILE_SIZE_HEADER: str(size),
    }
    if (wanted := request.headers.get("range")) is not None:
        _check_range(wanted, size)
    if wanted is not None or not _accepts_gzip(request):
        return FileResponse(path, media_type="application/octet-stream", headers=headers)
    return StreamingResponse(
        _gzipped(path),
        media_type="application/octet-stream",
        headers={**headers, "Content-Encoding": "gzip"},
    )
