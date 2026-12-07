"""A worker's outgoing HTTP, passed to the instance with its reports under a test's control.

`ReportHook` wraps the transport a worker's client uses. Ahead of each report it calls
`before(n, request)`, with `n` counting reports from 1. `before` may raise to lose the
report on the way, as `lose` does, return a response to answer it in the instance's
place, or return None to let it through. Reports that reach the instance are kept, in
order, in `delivered`, and the raw bodies of every call that did in `bodies`. Pass
`call="failure"` to handle build-failure reports instead, or `call="pgn"` for PGN
uploads, whose gzip bodies are only in `bodies`. `FinishedPairsHook` lets every report
through and sets `reported` once one that finishes pairs is in.
"""

import json
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2

if TYPE_CHECKING:
    from collections.abc import Callable


def lose(request: httpx2.Request) -> None:
    """Lose a call on the way, as a network outage or a stopped instance would."""
    raise httpx2.ConnectError("the instance is down", request=request)


def too_many_requests() -> httpx2.Response:
    """The instance (or a proxy in front of it) asking the worker to slow down."""
    status = HTTPStatus.TOO_MANY_REQUESTS
    return httpx2.Response(
        status, json={"type": "about:blank", "title": status.phrase, "status": status}
    )


class ReportHook(httpx2.AsyncBaseTransport):
    def __init__(
        self,
        inner: httpx2.AsyncBaseTransport,
        before: Callable[[int, httpx2.Request], httpx2.Response | None],
        call: str = "report",
    ) -> None:
        self._inner = inner
        self._before = before
        self._suffix = f"/{call}"
        self.reports = 0
        self.delivered: list[dict] = []
        self.bodies: list[bytes] = []
        self._delivery = anyio.Event()

    async def delivery_after(self, count: int) -> None:
        """Wait until more than `count` calls have reached the instance."""
        while len(self.bodies) <= count:
            await self._delivery.wait()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if not request.url.path.endswith(self._suffix):
            return await self._inner.handle_async_request(request)
        self.reports += 1
        if (answer := self._before(self.reports, request)) is not None:
            return answer
        response = await self._inner.handle_async_request(request)
        if response.status_code in {HTTPStatus.OK, HTTPStatus.NO_CONTENT}:
            self.bodies.append(request.content)
            if request.headers.get("content-type") == "application/json":
                self.delivered.append(json.loads(request.content))
            self._delivery.set()
            self._delivery = anyio.Event()
        return response


class FinishedPairsHook(ReportHook):
    """Sets `reported` once a report that finishes pairs has been delivered."""

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        super().__init__(inner, lambda _n, _request: None)
        self.reported = anyio.Event()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await super().handle_async_request(request)
        if self.delivered and self.delivered[-1]["finished"]:
            self.reported.set()
        return response
