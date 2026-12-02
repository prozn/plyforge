"""A client for Server-Sent Events that reads the stream as the app writes it.

httpx2's ASGI transport waits for the whole body before it returns, and an event
stream never ends, so this drives the ASGI app itself: the response arrives event by
event, and leaving the context manager disconnects the client.
"""

import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from anyio.abc import ObjectReceiveStream
    from starlette.types import ASGIApp, Message

# Long enough for a report to reach the stream, short enough to fail fast.
EVENT_TIMEOUT = 5.0


@dataclass
class EventStream:
    status: int
    headers: httpx2.Headers
    # The body when the response is not a stream, such as a problem.
    body: bytes
    _chunks: ObjectReceiveStream[bytes]
    _buffer: str = field(default="")

    async def next_event(self) -> dict:
        """The next event's JSON data, skipping keep-alive comments."""
        with anyio.fail_after(EVENT_TIMEOUT):
            while True:
                while "\n\n" in self._buffer:
                    frame, self._buffer = self._buffer.split("\n\n", 1)
                    data = [line[6:] for line in frame.split("\n") if line.startswith("data: ")]
                    if data:
                        return json.loads("\n".join(data))
                self._buffer += (await self._chunks.receive()).decode()

    async def no_event_yet(self) -> bool:
        """Whether nothing but keep-alive comments has arrived so far."""
        try:
            with anyio.fail_after(0.2):
                await self.next_event()
        except TimeoutError:
            return True
        return False

    async def ended(self) -> bool:
        """Whether the server ends the stream, skipping any events still on the way."""
        with anyio.fail_after(EVENT_TIMEOUT):
            try:
                while True:
                    await self._chunks.receive()
            except anyio.EndOfStream:
                return True

    def problem(self) -> dict:
        return json.loads(self.body)


@asynccontextmanager
async def event_stream(
    app: ASGIApp, url: str, headers: dict[str, str] | None = None
) -> AsyncGenerator[EventStream]:
    request = httpx2.Request("GET", url, headers=headers)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": request.url.scheme,
        "path": request.url.path,
        "raw_path": request.url.raw_path.split(b"?")[0],
        "query_string": request.url.query,
        "root_path": "",
        "headers": [(k.lower(), v) for k, v in request.headers.raw],
        "client": ("127.0.0.1", 123),
        "server": (request.url.host, request.url.port or 80),
    }
    send_chunk, chunks = anyio.create_memory_object_stream[bytes](100)
    started = anyio.Event()
    disconnected = anyio.Event()
    start: dict = {}
    body = bytearray()
    sent_request = False

    async def receive() -> Message:
        nonlocal sent_request
        if not sent_request:
            sent_request = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            start.update(message)
            if message["status"] == HTTPStatus.OK:
                started.set()
        elif message["type"] == "http.response.body":
            if start["status"] == HTTPStatus.OK:
                await send_chunk.send(message.get("body", b""))
            else:
                body.extend(message.get("body", b""))
                if not message.get("more_body"):
                    started.set()

    async def run() -> None:
        async with send_chunk:
            await app(scope, receive, send)

    async with chunks, anyio.create_task_group() as tasks:
        tasks.start_soon(run)
        with anyio.fail_after(EVENT_TIMEOUT):
            await started.wait()
        try:
            yield EventStream(
                status=start["status"],
                headers=httpx2.Headers(
                    [(k.decode(), v.decode()) for k, v in start.get("headers", [])]
                ),
                body=bytes(body),
                _chunks=chunks,
            )
        finally:
            disconnected.set()
