"""In-memory publish/subscribe for live updates (ADR 0002).

One server process holds every subscriber, so publishing is a loop over them. If a
team ever runs more than one process, Postgres fan-out goes behind this same
interface.
"""

from contextlib import contextmanager
from typing import TYPE_CHECKING

import anyio

if TYPE_CHECKING:
    from collections.abc import Generator

    from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream

# Events a subscriber may fall behind by before it is dropped. A dropped subscriber's
# stream ends, and the browser reconnects and refetches the REST snapshot.
BACKLOG = 64


class Broker[E]:
    """Hands each event to the subscribers of its test and to those of every test."""

    def __init__(self, backlog: int = BACKLOG) -> None:
        self._backlog = backlog
        # Each subscriber's stream, with the test it follows or None for every test.
        self._subscribers: dict[MemoryObjectSendStream[E], int | None] = {}
        # The session each subscriber's stream was opened with, if any.
        self._sessions: dict[MemoryObjectSendStream[E], bytes] = {}

    def publish(self, test_id: int, event: E) -> None:
        for stream, follows in list(self._subscribers.items()):
            if follows not in (None, test_id):
                continue
            try:
                stream.send_nowait(event)
            except anyio.WouldBlock:
                self._drop(stream)

    @contextmanager
    def subscribe(
        self, test_id: int | None = None, session: bytes | None = None
    ) -> Generator[MemoryObjectReceiveStream[E]]:
        """The events of one test, or of every test when `test_id` is None, published
        from now until the block ends, the subscriber falls too far behind, or the
        `session` it was opened with ends."""
        send, receive = anyio.create_memory_object_stream[E](self._backlog)
        self._subscribers[send] = test_id
        if session is not None:
            self._sessions[send] = session
        try:
            yield receive
        finally:
            self._drop(send)
            receive.close()

    def end_session(self, session: bytes) -> None:
        """End the streams opened with a session that has just ended."""
        for stream, opened_with in list(self._sessions.items()):
            if opened_with == session:
                self._drop(stream)

    def close(self) -> None:
        """End every subscriber's stream, so open responses finish on shutdown."""
        for stream in list(self._subscribers):
            self._drop(stream)

    def _drop(self, stream: MemoryObjectSendStream[E]) -> None:
        self._subscribers.pop(stream, None)
        self._sessions.pop(stream, None)
        stream.close()
