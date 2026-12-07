"""Changing your own password from Account."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2

from conftest import PASSWORD

if TYPE_CHECKING:
    from conftest import Instance

NEW_PASSWORD = "a brand new password"  # noqa: S105  # test accounts only


async def _sign_in(instance: Instance, password: str) -> httpx2.Response:
    browser = await instance.browser()
    return await browser.post("/auth/sign-in", json={"username": "bob", "password": password})


async def test_changing_the_password_signs_in_with_the_new_one_only(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    changed = await bob.post(
        "/auth/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    )

    assert changed.status_code == HTTPStatus.OK, changed.text
    assert changed.json()["username"] == "bob"
    assert (await _sign_in(instance, NEW_PASSWORD)).status_code == HTTPStatus.OK
    assert (await _sign_in(instance, PASSWORD)).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_wrong_current_password_changes_nothing(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    refused = await bob.post(
        "/auth/password", json={"current_password": "not my password", "new_password": NEW_PASSWORD}
    )

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert refused.json()["type"] == "current-password-wrong"
    assert (await bob.get("/api/v1/me")).status_code == HTTPStatus.OK
    assert (await _sign_in(instance, PASSWORD)).status_code == HTTPStatus.OK


async def test_changing_the_password_ends_every_session_and_starts_a_fresh_one(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    phone = await instance.browser()
    await phone.post("/auth/sign-in", json={"username": "bob", "password": PASSWORD})
    old_cookie = bob.cookies["plyforge_session"]

    await bob.post(
        "/auth/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    )

    assert bob.cookies["plyforge_session"] != old_cookie
    assert (await bob.get("/api/v1/me")).status_code == HTTPStatus.OK
    assert (await phone.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED
    stale = await instance.browser()
    stale.cookies.set("plyforge_session", old_cookie)
    assert (await stale.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED


async def test_changing_the_password_voids_an_outstanding_reset_link(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    made = await instance.client.post("/api/v1/users/bob/password-reset")
    token = httpx2.URL(made.json()["link"]).params["token"]

    await bob.post(
        "/auth/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    )
    reset = await (await instance.browser()).post(
        "/auth/password-reset", json={"token": token, "password": "the admin's choice"}
    )

    assert reset.status_code == HTTPStatus.NOT_FOUND
    assert reset.json()["type"] == "reset-link-invalid"


async def test_an_account_without_a_password_is_sent_to_an_admin(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    token = await instance.invite()
    octo = await instance.browser()
    await instance.github_sign_in(octo, "octocat", invite=token)
    await octo.post("/auth/register", json={"username": "octo", "github": True, "invite": token})

    refused = await octo.post(
        "/auth/password", json={"current_password": "", "new_password": NEW_PASSWORD}
    )

    assert refused.status_code == HTTPStatus.CONFLICT
    assert refused.json()["type"] == "password-not-set"
    methods = await octo.get("/api/v1/me/sign-in-methods")
    assert methods.json()["password"] is False


async def test_a_too_short_new_password_changes_nothing(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    made = await instance.client.post("/api/v1/users/bob/password-reset")
    token = httpx2.URL(made.json()["link"]).params["token"]

    refused = await bob.post(
        "/auth/password", json={"current_password": PASSWORD, "new_password": "short"}
    )

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert (await bob.get("/api/v1/me")).status_code == HTTPStatus.OK
    assert (await _sign_in(instance, PASSWORD)).status_code == HTTPStatus.OK
    reset = await (await instance.browser()).post(
        "/auth/password-reset", json={"token": token, "password": NEW_PASSWORD}
    )
    assert reset.status_code == HTTPStatus.OK


async def test_changing_a_password_takes_a_browser_session(instance: Instance) -> None:
    await instance.create_first_admin()
    created = await instance.client.post(
        "/api/v1/api-tokens", json={"label": "ci", "scope": "write"}
    )
    body = {"current_password": PASSWORD, "new_password": NEW_PASSWORD}

    signed_out = await (await instance.browser()).post("/auth/password", json=body)
    async with httpx2.AsyncClient(
        transport=instance.transport,
        base_url=instance.url,
        headers={"Authorization": f"Bearer {created.json()['token']}"},
    ) as script:
        scripted = await script.post("/auth/password", json=body)

    assert signed_out.status_code == HTTPStatus.UNAUTHORIZED
    assert signed_out.json()["type"] == "unauthenticated"
    assert scripted.status_code == HTTPStatus.UNAUTHORIZED
    assert scripted.json()["type"] == "token-not-accepted"
    assert (await instance.client.get("/api/v1/me")).status_code == HTTPStatus.OK


async def test_an_account_awaiting_approval_cant_change_its_password(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.open_registration()
    bob = await instance.browser()
    await bob.post("/auth/register", json={"username": "bob", "password": PASSWORD})

    refused = await bob.post(
        "/auth/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    )

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert refused.json()["type"] == "awaiting-approval"
