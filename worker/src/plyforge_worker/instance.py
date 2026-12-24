"""The worker's side of the worker protocol: one method per call."""

import contextlib
from http import HTTPStatus
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from plyforge_protocol import (
    PROTOCOL_VERSION,
    PROTOCOL_VERSION_HEADER,
    SERVER_VERSION_HEADER,
    WORKER_ID_HEADER,
    BatchOffer,
    BatchRequest,
    BenchFailure,
    BenchReply,
    BenchReport,
    DatagenBench,
    DatagenReport,
    Failure,
    Hello,
    Report,
    ReportReply,
    StopBatch,
    Welcome,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    import httpx2

    from plyforge_protocol import CpuSet
    from plyforge_worker.config import WorkerConfig


_BENCH_REPLY: TypeAdapter[BenchReply] = TypeAdapter(BenchReply)


class InstanceProblem(Exception):  # named after the RFC 9457 problem it carries
    """The instance answered with problem details; `type` says what kind."""

    def __init__(self, status: int, type_: str, detail: str) -> None:
        super().__init__(f"{status} {type_}: {detail}")
        self.status = status
        self.type = type_
        self.detail = detail


class InstanceClient:
    """Calls the instance's `/worker` endpoints with the worker's credentials."""

    def __init__(self, http: httpx2.AsyncClient, config: WorkerConfig) -> None:
        self._http = http
        self._headers = {
            "Authorization": f"Bearer {config.token}",
            WORKER_ID_HEADER: str(config.worker_id),
            PROTOCOL_VERSION_HEADER: str(PROTOCOL_VERSION),
        }
        # The instance's version, as its latest reply gave it; None before the first.
        self.server_version: str | None = None

    def _note_version(self, response: httpx2.Response) -> None:
        if version := response.headers.get(SERVER_VERSION_HEADER):
            self.server_version = version

    async def hello(self, hello: Hello) -> Welcome:
        return Welcome.model_validate(
            await self._post("/worker/hello", hello.model_dump(mode="json"))
        )

    async def request_batch(self, free: CpuSet, playing: list[int]) -> BatchOffer:
        """Ask for a Batch on the worker's `free` CPUs while it plays the Batches with the
        IDs `playing` on the others."""
        body = BatchRequest(free=free, playing=playing).model_dump(mode="json")
        return BatchOffer.model_validate(await self._post("/worker/batch", body))

    async def bench(self, batch_id: int, report: BenchReport | BenchFailure) -> BenchReply:
        body = report.model_dump(mode="json")
        return _BENCH_REPLY.validate_python(
            await self._post(f"/worker/batch/{batch_id}/bench", body)
        )

    async def datagen_bench(self, batch_id: int, report: DatagenBench) -> ReportReply:
        body = report.model_dump(mode="json")
        return ReportReply.model_validate(await self._post(f"/worker/batch/{batch_id}/bench", body))

    async def failure(self, batch_id: int, failure: Failure) -> StopBatch:
        body = failure.model_dump(mode="json")
        return StopBatch.model_validate(await self._post(f"/worker/batch/{batch_id}/failure", body))

    async def report(self, batch_id: int, report: Report | DatagenReport) -> ReportReply:
        body = report.model_dump(mode="json")
        return ReportReply.model_validate(
            await self._post(f"/worker/batch/{batch_id}/report", body)
        )

    async def upload_pgn(self, batch_id: int, body: bytes) -> None:
        """`PUT /worker/batch/{id}/pgn` with a gzip PGN."""
        await self._put(f"/worker/batch/{batch_id}/pgn", body, "application/gzip")

    async def upload_chunk(self, batch_id: int, index: int, body: bytes) -> ReportReply:
        """`PUT /worker/batch/{id}/chunks/{index}` with a finished Chunk's viriformat."""
        path = f"/worker/batch/{batch_id}/chunks/{index}"
        reply = await self._put(path, body, "application/octet-stream")
        return ReportReply.model_validate(reply.json())

    @contextlib.asynccontextmanager
    async def file(self, sha256: str, offset: int = 0) -> AsyncGenerator[httpx2.Response]:
        """The streamed reply to `GET /worker/files/{sha256}`, from byte `offset` of the
        file on, or gzip-encoded from the start. Raises InstanceProblem for an error."""
        headers = {**self._headers, "Accept-Encoding": "gzip"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        async with self._http.stream("GET", f"/worker/files/{sha256}", headers=headers) as reply:
            self._note_version(reply)
            if reply.status_code not in {HTTPStatus.OK, HTTPStatus.PARTIAL_CONTENT}:
                await reply.aread()  # an error, or a redirect, which is no file either
                raise _problem(reply)
            yield reply

    async def _put(self, path: str, body: bytes, content_type: str) -> httpx2.Response:
        headers = {**self._headers, "Content-Type": content_type}
        response = await self._http.put(path, content=body, headers=headers)
        self._note_version(response)
        if response.is_error:
            raise _problem(response)
        return response

    async def _post(self, path: str, body: object) -> object:
        response = await self._http.post(path, json=body, headers=self._headers)
        self._note_version(response)
        if response.is_error:
            raise _problem(response)
        return response.json()


def _problem(response: httpx2.Response) -> InstanceProblem:
    try:
        problem = response.json()
    except ValueError:
        problem = {}
    if not isinstance(problem, dict):
        problem = {}
    return InstanceProblem(
        response.status_code,
        str(problem.get("type", "about:blank")),
        str(problem.get("detail") or response.reason_phrase),
    )
