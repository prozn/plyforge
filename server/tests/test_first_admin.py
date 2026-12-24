"""The first start of an instance and creating its first admin."""

from http import HTTPStatus
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from conftest import Instance, StartInstance


async def test_first_admin_is_created_from_the_setup_link_and_signed_in(instance: Instance) -> None:
    await instance.create_first_admin(username="ada")

    me = await instance.client.get("/api/v1/me")
    assert me.status_code == HTTPStatus.OK
    assert me.json() == {
        "username": "ada",
        "role": "admin",
        "status": "active",
        "datagen_permission": False,
    }


async def test_setup_link_stops_working_once_an_admin_exists(instance: Instance) -> None:
    token = instance.setup_token()
    await instance.create_first_admin(username="ada")

    again = await instance.client.post(
        "/auth/setup", json={"token": token, "username": "mallory", "password": "hunter2hunter2"}
    )

    assert again.status_code == HTTPStatus.FORBIDDEN
    assert again.headers["content-type"] == "application/problem+json"
    assert again.json()["type"] == "setup-link-invalid"


async def test_a_wrong_setup_token_is_refused(instance: Instance) -> None:
    response = await instance.client.post(
        "/auth/setup", json={"token": "guess", "username": "mallory", "password": "hunter2hunter2"}
    )

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert (await instance.client.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_each_start_without_an_admin_prints_a_fresh_link(
    start_instance: StartInstance,
) -> None:
    async with start_instance() as first:
        old_token = first.setup_token()
    async with start_instance() as restarted:
        new_token = restarted.setup_token()
        stale = await restarted.client.post(
            "/auth/setup",
            json={"token": old_token, "username": "ada", "password": "correct horse"},
        )
        assert new_token != old_token
        assert stale.status_code == HTTPStatus.FORBIDDEN
        await restarted.create_first_admin()


async def test_no_link_is_printed_once_an_admin_exists(start_instance: StartInstance) -> None:
    async with start_instance() as first:
        await first.create_first_admin()
    first.caplog.clear()

    async with start_instance() as restarted:
        assert "setup?token=" not in restarted.caplog.text
