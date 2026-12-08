"""A bounded, process-local password-guessing budget per client address (ADR 0006)."""

import math
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from http import HTTPStatus
from ipaddress import IPv6Address, IPv6Network, ip_address
from typing import TYPE_CHECKING

from plyforge.problems import Problem

if TYPE_CHECKING:
    from collections.abc import Generator

_WINDOW = timedelta(minutes=1)
_MAX_FAILURES = 5
_MAX_CLIENT_WINDOWS = 10_000


@dataclass
class _Window:
    expires_at: datetime
    attempts: int = 0


@dataclass
class SignInAttempt:
    failed: bool = False


def _client_key(client_address: str) -> str:
    try:
        address = ip_address(client_address)
    except ValueError:
        # ASGI may omit the peer address, or supply a non-IP transport identifier.
        return client_address
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(IPv6Network((address, 64), strict=False))
    return str(address)


def _throttled(until: datetime, now: datetime) -> Problem:
    seconds = max(1, math.ceil((until - now).total_seconds()))
    return Problem(
        HTTPStatus.TOO_MANY_REQUESTS,
        "sign-in-throttled",
        f"Too many sign-in attempts from this address. Try again in {seconds} seconds.",
        headers={"Retry-After": str(seconds)},
    )


class SignInThrottle:
    def __init__(self) -> None:
        self._windows: OrderedDict[str, _Window] = OrderedDict()

    @contextmanager
    def attempt(self, client_address: str, now: datetime) -> Generator[SignInAttempt]:
        """Reserve before any await; only a failed password check keeps its place.

        All calls run on the instance's one event loop. In-flight checks count too,
        so simultaneous requests cannot all pass an unchanged failure counter.
        """
        client_key = _client_key(client_address)
        while self._windows:
            oldest = next(iter(self._windows.values()))
            if oldest.expires_at > now:
                break
            self._windows.popitem(last=False)

        window = self._windows.get(client_key)
        if window is None:
            if len(self._windows) >= _MAX_CLIENT_WINDOWS:
                raise _throttled(next(iter(self._windows.values())).expires_at, now)
            window = _Window(now + _WINDOW)
            self._windows[client_key] = window
        if window.attempts >= _MAX_FAILURES:
            raise _throttled(window.expires_at, now)

        window.attempts += 1
        attempt = SignInAttempt()
        try:
            yield attempt
        finally:
            if not attempt.failed:
                window.attempts -= 1
                if window.attempts == 0 and self._windows.get(client_key) is window:
                    del self._windows[client_key]
