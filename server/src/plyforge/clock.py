from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """The source of the current time, replaced by a fake clock in tests."""

    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)
