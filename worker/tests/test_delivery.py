"""Giving up on a call the instance can't take, with time faked."""

import anyio
import httpx2
import pytest

from plyforge_worker.delivery import Undelivered, deliver


async def test_the_last_try_is_when_the_time_to_give_up_comes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """However long the backoff has grown to by then."""
    now = 0.0
    tries: list[float] = []

    async def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    async def send() -> None:
        tries.append(now)
        raise httpx2.ConnectError("the instance is down")

    monkeypatch.setattr(anyio, "sleep", sleep)
    monkeypatch.setattr(anyio, "current_time", lambda: now)

    with pytest.raises(Undelivered, match="the instance is down"):
        await deliver(1, "upload", send, give_up_after=60)

    assert tries[:3] == pytest.approx([0, 0.1, 0.3])
    assert tries[-1] == pytest.approx(60)
