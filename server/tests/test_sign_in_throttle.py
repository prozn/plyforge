"""Capacity and address normalization at the throttling module's public interface."""

from contextlib import ExitStack
from datetime import timedelta
from http import HTTPStatus

import pytest

from conftest import FakeClock
from plyforge.problems import Problem
from plyforge.sign_in_throttle import SignInThrottle


def test_full_capacity_refuses_new_clients_until_the_oldest_window_expires() -> None:
    clock = FakeClock()
    throttle = SignInThrottle()
    with throttle.attempt("198.18.0.0", clock.now()) as attempt:
        attempt.failed = True
    clock.advance(timedelta(seconds=10))
    for client in range(1, 10_000):
        with throttle.attempt(f"198.18.{client // 256}.{client % 256}", clock.now()) as attempt:
            attempt.failed = True

    with pytest.raises(Problem) as refused, throttle.attempt("192.0.2.1", clock.now()):
        pytest.fail("a new client was admitted while all 10,000 windows were occupied")
    assert refused.value.body.status == HTTPStatus.TOO_MANY_REQUESTS
    assert refused.value.body.type == "sign-in-throttled"
    assert refused.value.headers == {"Retry-After": "50"}

    # A full table still admits an existing client with budget remaining.
    with throttle.attempt("198.18.0.1", clock.now()):
        pass

    # Only the oldest window expires now, freeing one place for a new client.
    clock.advance(timedelta(seconds=50))
    with throttle.attempt("192.0.2.1", clock.now()) as attempt:
        attempt.failed = True
    with pytest.raises(Problem) as refused, throttle.attempt("192.0.2.2", clock.now()):
        pytest.fail("more than one place was freed before the remaining windows expired")
    assert refused.value.headers == {"Retry-After": "10"}

    clock.advance(timedelta(seconds=10))
    with throttle.attempt("192.0.2.2", clock.now()):
        pass


@pytest.mark.parametrize(
    ("original", "equivalent"),
    [
        ("2001:db8:abcd:1::1", "2001:0db8:abcd:0001:0000:0000:0000:0001"),
        ("192.0.2.1", "::ffff:192.0.2.1"),
        ("unknown", "unknown"),
    ],
)
def test_equivalent_addresses_share_the_same_budget(original: str, equivalent: str) -> None:
    clock = FakeClock()
    throttle = SignInThrottle()
    for _ in range(5):
        with throttle.attempt(original, clock.now()) as attempt:
            attempt.failed = True

    with pytest.raises(Problem) as refused, throttle.attempt(equivalent, clock.now()):
        pytest.fail("an equivalent address bypassed the exhausted budget")
    assert refused.value.body.status == HTTPStatus.TOO_MANY_REQUESTS


def test_inflight_sign_ins_reserve_capacity_and_release_it_on_success() -> None:
    clock = FakeClock()
    throttle = SignInThrottle()
    with ExitStack() as inflight:
        for _ in range(5):
            inflight.enter_context(throttle.attempt("192.0.2.1", clock.now()))
        with pytest.raises(Problem) as refused, throttle.attempt("192.0.2.1", clock.now()):
            pytest.fail("in-flight password checks did not reserve their places")
        assert refused.value.body.status == HTTPStatus.TOO_MANY_REQUESTS
        assert refused.value.body.detail == (
            "Too many sign-in attempts from this address. Try again in 60 seconds."
        )

    # Every reservation finished successfully; no failure budget was consumed.
    with throttle.attempt("192.0.2.1", clock.now()):
        pass
