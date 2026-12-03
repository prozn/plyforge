"""A worker's outgoing HTTP, passed to the instance with its file downloads under a
test's control.

`FileHook` wraps the transport a worker's client uses. Ahead of the n-th download,
counting from 1, it awaits `before(n)`, which may raise to lose the download on the
way, and passes the instance's answer through `tamper(n, body)`, which may change the
file's bytes. `downloads` counts the downloads it saw.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


class FileHook(httpx2.AsyncBaseTransport):
    """A worker's outgoing HTTP, with its file downloads under a test's control.

    Ahead of the n-th download, counting from 1, it awaits `before(n)`, and passes the
    instance's answer through `tamper(n, body)`, which may change the file's bytes.
    Requests reach the instance one at a time, as the harness's one database connection
    needs: reports go on beside a download."""

    def __init__(
        self,
        inner: httpx2.AsyncBaseTransport,
        before: Callable[[int], Awaitable[None]] | None = None,
        tamper: Callable[[int, bytes], bytes] | None = None,
    ) -> None:
        self._inner = inner
        self._before = before
        self._tamper = tamper
        self.downloads = 0
        self._one_at_a_time = anyio.Lock()

    async def _pass_on(self, request: httpx2.Request) -> httpx2.Response:
        async with self._one_at_a_time:
            response = await self._inner.handle_async_request(request)
            await response.aread()
            return response

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if not request.url.path.startswith("/worker/files/"):
            return await self._pass_on(request)
        self.downloads += 1
        n = self.downloads
        if self._before is not None:
            await self._before(n)
        response = await self._pass_on(request)
        if self._tamper is None or response.status_code != HTTPStatus.OK:
            return response
        body = await response.aread()  # decoded, if it came gzip-encoded
        return httpx2.Response(response.status_code, content=self._tamper(n, body))
