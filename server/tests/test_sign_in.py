"""Password sign-in and the session cookie."""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2
import pytest

from conftest import CSRF, race
from plyforge.db import Database

if TYPE_CHECKING:
    from conftest import Instance, StartInstance


async def _signed_out_admin(instance: Instance) -> str:
    """Create the admin "ada", sign her out and return her password."""
    password = await instance.create_first_admin(username="ada")
    await instance.client.post("/auth/sign-out")
    instance.client.cookies.clear()
    return password


async def _fail_sign_ins(
    client: httpx2.AsyncClient,
    times: int,
    *,
    username: str = "ada",
    headers: dict[str, str] | None = None,
) -> None:
    for _ in range(times):
        response = await client.post(
            "/auth/sign-in",
            json={"username": username, "password": "wrong password"},
            headers=headers,
        )
        assert response.status_code == HTTPStatus.UNAUTHORIZED


def _cookie_attributes(response: httpx2.Response) -> set[str]:
    return {part.strip().lower() for part in response.headers["set-cookie"].split(";")[1:]}


async def test_signing_in_sets_an_httponly_lax_session_cookie(instance: Instance) -> None:
    password = await _signed_out_admin(instance)

    response = await instance.client.post(
        "/auth/sign-in", json={"username": "ADA", "password": password}
    )

    assert response.status_code == HTTPStatus.OK
    assert response.json()["username"] == "ada"
    attributes = _cookie_attributes(response)
    assert {"httponly", "samesite=lax"} <= attributes
    assert "secure" not in attributes
    assert (await instance.client.get("/api/v1/me")).json()["username"] == "ada"


async def test_the_cookie_is_secure_over_https(start_instance: StartInstance) -> None:
    async with start_instance(url="https://plyforge.example") as instance:
        password = await _signed_out_admin(instance)

        response = await instance.client.post(
            "/auth/sign-in", json={"username": "ada", "password": password}
        )

        assert "secure" in _cookie_attributes(response)


async def test_a_wrong_password_is_refused(instance: Instance) -> None:
    await _signed_out_admin(instance)

    response = await instance.client.post(
        "/auth/sign-in", json={"username": "ada", "password": "not the password"}
    )

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["type"] == "invalid-credentials"
    assert "set-cookie" not in response.headers


async def test_an_unknown_user_gets_the_same_answer(instance: Instance) -> None:
    response = await instance.client.post(
        "/auth/sign-in", json={"username": "nobody", "password": "correct horse"}
    )

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["type"] == "invalid-credentials"


async def test_failed_sign_ins_are_throttled_until_the_window_expires(instance: Instance) -> None:
    """Changing usernames or forwarding headers cannot bypass the client's limit."""
    password = await _signed_out_admin(instance)
    for username in ("ada", "ADA", "nobody", "another", "ada"):
        response = await instance.client.post(
            "/auth/sign-in", json={"username": username, "password": "wrong password"}
        )
        assert response.status_code == HTTPStatus.UNAUTHORIZED

    instance.clock.advance(timedelta(seconds=10))
    response = await instance.client.post(
        "/auth/sign-in",
        json={"username": "ada", "password": password},
        headers={"X-Forwarded-For": "192.0.2.42", "Forwarded": "for=192.0.2.42"},
    )
    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert response.json()["type"] == "sign-in-throttled"
    assert response.headers["retry-after"] == "50"
    assert response.json()["detail"] == (
        "Too many sign-in attempts from this address. Try again in 50 seconds."
    )
    assert "set-cookie" not in response.headers

    # A refusal does not extend the window, even for a correct password.
    instance.clock.advance(timedelta(seconds=50))
    response = await instance.client.post(
        "/auth/sign-in", json={"username": "ada", "password": password}
    )
    assert response.status_code == HTTPStatus.OK


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("trusted_proxies", "expected"),
    [("127.0.0.0/8", HTTPStatus.OK), ("198.51.100.1", HTTPStatus.TOO_MANY_REQUESTS)],
)
async def test_only_trusted_proxies_can_supply_a_client_address(
    start_instance: StartInstance, trusted_proxies: str, expected: HTTPStatus
) -> None:
    async with start_instance(trusted_proxies=trusted_proxies) as instance:
        password = await _signed_out_admin(instance)
        await _fail_sign_ins(instance.client, 5, headers={"X-Forwarded-For": "192.0.2.1"})

        response = await instance.client.post(
            "/auth/sign-in",
            json={"username": "ada", "password": password},
            headers={"X-Forwarded-For": "192.0.2.2"},
        )
        assert response.status_code == expected


async def test_guessing_does_not_block_another_address_or_existing_sessions(
    instance: Instance,
) -> None:
    password = await instance.create_first_admin(username="ada")
    await _fail_sign_ins(instance.client, 5)

    assert (await instance.client.get("/api/v1/me")).status_code == HTTPStatus.OK
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=instance.app, client=("192.0.2.42", 1234)),
        base_url=instance.url,
        headers=CSRF,
    ) as usual_browser:
        response = await usual_browser.post(
            "/auth/sign-in", json={"username": "ada", "password": password}
        )
        assert response.status_code == HTTPStatus.OK


async def test_rotating_ipv6_addresses_share_a_budget_within_a_subnet(
    start_instance: StartInstance,
) -> None:
    async with start_instance(trusted_proxies="127.0.0.1") as instance:
        password = await _signed_out_admin(instance)
        for address in (
            "2001:db8:abcd:1::1",
            "2001:db8:abcd:1::2",
            "2001:db8:abcd:1::3",
            "2001:db8:abcd:1::4",
            "2001:db8:abcd:1::5",
        ):
            response = await instance.client.post(
                "/auth/sign-in",
                json={"username": "ada", "password": "wrong password"},
                headers={"X-Forwarded-For": address},
            )
            assert response.status_code == HTTPStatus.UNAUTHORIZED

        response = await instance.client.post(
            "/auth/sign-in",
            json={"username": "ada", "password": password},
            headers={"X-Forwarded-For": "2001:db8:abcd:1::6"},
        )
        assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert response.json()["type"] == "sign-in-throttled"

        response = await instance.client.post(
            "/auth/sign-in",
            json={"username": "ada", "password": password},
            headers={"X-Forwarded-For": "2001:db8:abcd:2::1"},
        )
        assert response.status_code == HTTPStatus.OK


async def test_successes_neither_count_as_failures_nor_clear_them(instance: Instance) -> None:
    password = await _signed_out_admin(instance)
    await _fail_sign_ins(instance.client, 4)
    for _ in range(6):
        response = await instance.client.post(
            "/auth/sign-in", json={"username": "ada", "password": password}
        )
        assert response.status_code == HTTPStatus.OK
    response = await instance.client.post(
        "/auth/sign-in", json={"username": "ada", "password": "wrong password"}
    )
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    response = await instance.client.post(
        "/auth/sign-in", json={"username": "ada", "password": password}
    )
    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS


async def test_overlapping_password_checks_reserve_the_last_attempt(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await _signed_out_admin(instance)

        async def guess() -> httpx2.Response:
            return await instance.client.post(
                "/auth/sign-in", json={"username": "ada", "password": "wrong password"}
            )

        await _fail_sign_ins(instance.client, 4)
        first, overlapping = await race(
            own_database,
            "LOCK TABLE users IN ACCESS EXCLUSIVE MODE",
            guess,
            guess,
            at="SELECT users.id",
        )
        assert first.status_code == HTTPStatus.UNAUTHORIZED
        assert overlapping.status_code == HTTPStatus.TOO_MANY_REQUESTS


async def test_restarting_clears_the_process_local_limit(start_instance: StartInstance) -> None:
    async with start_instance() as first:
        await _fail_sign_ins(first.client, 5, username="nobody")
        response = await first.client.post(
            "/auth/sign-in", json={"username": "nobody", "password": "wrong password"}
        )
        assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
    async with start_instance() as restarted:
        response = await restarted.client.post(
            "/auth/sign-in", json={"username": "nobody", "password": "wrong password"}
        )
        assert response.status_code == HTTPStatus.UNAUTHORIZED


async def test_signing_out_ends_the_session(instance: Instance) -> None:
    await instance.create_first_admin()
    cookie = instance.client.cookies["plyforge_session"]

    await instance.client.post("/auth/sign-out")
    instance.client.cookies.set("plyforge_session", cookie)

    assert (await instance.client.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_session_survives_a_restart(start_instance: StartInstance) -> None:
    async with start_instance() as first:
        await first.create_first_admin()
        cookie = first.client.cookies["plyforge_session"]

    async with start_instance() as restarted:
        restarted.client.cookies.set("plyforge_session", cookie)
        assert (await restarted.client.get("/api/v1/me")).status_code == HTTPStatus.OK


async def test_a_session_lapses_after_30_days_unused(instance: Instance) -> None:
    await instance.create_first_admin()

    instance.clock.advance(timedelta(days=30))

    assert (await instance.client.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_using_a_session_renews_it(instance: Instance) -> None:
    await instance.create_first_admin()

    for _ in range(3):
        instance.clock.advance(timedelta(days=20))
        assert (await instance.client.get("/api/v1/me")).status_code == HTTPStatus.OK
