"""A local HTTP receiver for the instance's outgoing webhooks.

`WebhookReceiver.transport` stands in for the network: the instance's webhook client
sends through it, and every request it gets is kept in `requests`, in order. By default
it answers 204; `answer` queues responses to give first, one per request, such as a 500
or a 429 with `Retry-After`, and `down` makes it refuse to connect. `request_after(n)`
waits until more than `n` requests have come.
"""

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from http import HTTPStatus

import anyio
import httpx2


@dataclass(frozen=True)
class Received:
    url: str
    headers: httpx2.Headers
    body: bytes

    def json(self) -> dict:
        return json.loads(self.body)


@dataclass
class WebhookReceiver:
    requests: list[Received] = field(default_factory=list)
    # Answers to give, in order, before the default.
    answers: list[httpx2.Response] = field(default_factory=list)
    # Refuse every connection while set.
    down: bool = False
    _arrived: anyio.Event | None = None

    @property
    def transport(self) -> httpx2.AsyncBaseTransport:
        return httpx2.MockTransport(self._handle)

    def answer(self, *responses: httpx2.Response) -> None:
        self.answers.extend(responses)

    def failing(self, count: int, status: int = HTTPStatus.INTERNAL_SERVER_ERROR) -> None:
        """Answer the next `count` requests with `status`."""
        self.answer(*(httpx2.Response(status, text="receiver broke") for _ in range(count)))

    async def request_after(self, count: int) -> Received:
        """Wait until more than `count` requests have come; returns the next one."""
        while len(self.requests) <= count:
            if self._arrived is None:
                self._arrived = anyio.Event()
            await self._arrived.wait()
        return self.requests[count]

    async def _handle(self, request: httpx2.Request) -> httpx2.Response:
        if self.down:
            raise httpx2.ConnectError("connection refused", request=request)
        self.requests.append(Received(str(request.url), request.headers, await request.aread()))
        if self._arrived is not None:
            self._arrived.set()
            self._arrived = None
        if self.answers:
            return self.answers.pop(0)
        return httpx2.Response(HTTPStatus.NO_CONTENT)


def verify(secret: str, received: Received) -> bool:
    """Whether a delivery carries a valid Standard Webhooks signature under `secret`,
    worked out from the specification: HMAC-SHA256 of `id.timestamp.body`, base64, after
    `v1,`."""
    key = base64.b64decode(secret.removeprefix("whsec_"))
    message_id = received.headers["webhook-id"]
    timestamp = received.headers["webhook-timestamp"]
    signed = f"{message_id}.{timestamp}.".encode() + received.body
    expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    offered = [s.removeprefix("v1,") for s in received.headers["webhook-signature"].split()]
    return any(hmac.compare_digest(expected, s) for s in offered)
