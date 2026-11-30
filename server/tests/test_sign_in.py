"""Password sign-in and the session cookie."""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx2

    from conftest import Instance, StartInstance


async def _signed_out_admin(instance: Instance) -> str:
    """Create the admin "ada", sign her out and return her password."""
    password = await instance.create_first_admin(username="ada")
    await instance.client.post("/auth/sign-out")
    instance.client.cookies.clear()
    return password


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
