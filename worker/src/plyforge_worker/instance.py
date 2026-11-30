"""The worker's side of the worker protocol: one method per call."""

from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from plyforge_protocol import (
    PROTOCOL_VERSION,
    PROTOCOL_VERSION_HEADER,
    WORKER_ID_HEADER,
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

if TYPE_CHECKING:
    import httpx2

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

    async def hello(self, hello: Hello) -> Welcome:
        return Welcome.model_validate(
            await self._post("/worker/hello", hello.model_dump(mode="json"))
        )

    async def request_batch(self) -> BatchOffer:
        return BatchOffer.model_validate(await self._post("/worker/batch", None))

    async def bench(self, batch_id: int, report: BenchReport | BenchFailure) -> BenchReply:
        body = report.model_dump(mode="json")
        return _BENCH_REPLY.validate_python(
            await self._post(f"/worker/batch/{batch_id}/bench", body)
        )

    async def failure(self, batch_id: int, failure: BuildFailure) -> StopBatch:
        body = failure.model_dump(mode="json")
        return StopBatch.model_validate(await self._post(f"/worker/batch/{batch_id}/failure", body))

    async def report(self, batch_id: int, report: Report) -> ReportReply:
        body = report.model_dump(mode="json")
        return ReportReply.model_validate(
            await self._post(f"/worker/batch/{batch_id}/report", body)
        )

    async def _post(self, path: str, body: object) -> object:
        response = await self._http.post(path, json=body, headers=self._headers)
        if response.is_error:
            try:
                problem = response.json()
            except ValueError:
                problem = {}
            raise InstanceProblem(
                response.status_code,
                str(problem.get("type", "about:blank")),
                str(problem.get("detail") or response.reason_phrase),
            )
        return response.json()
