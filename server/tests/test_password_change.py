"""Changing your own password from Account."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2

from conftest import PASSWORD, race
from plyforge.db import Database

if TYPE_CHECKING:
    from conftest import Instance, StartInstance

NEW_PASSWORD = "a brand new password"  # noqa: S105  # test accounts only


async def _sign_in_as(instance: Instance, username: str, password: str) -> httpx2.Response:
    browser = await instance.browser()
    return await browser.post("/auth/sign-in", json={"username": username, "password": password})


async def _sign_in(instance: Instance, password: str) -> httpx2.Response:
    return await _sign_in_as(instance, "bob", password)


async def _change_password(
    browser: httpx2.AsyncClient, current: str = PASSWORD, new: str = NEW_PASSWORD
) -> httpx2.Response:
    return await browser.post(
        "/auth/password", json={"current_password": current, "new_password": new}
    )


async def test_changing_the_password_signs_in_with_the_new_one_only(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    changed = await _change_password(bob)

    assert changed.status_code == HTTPStatus.OK, changed.text
    assert changed.json()["username"] == "bob"
    assert (await _sign_in(instance, NEW_PASSWORD)).status_code == HTTPStatus.OK
    assert (await _sign_in(instance, PASSWORD)).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_wrong_current_password_changes_nothing(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    refused = await _change_password(bob, current="not my password")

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

    await _change_password(bob)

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

    await _change_password(bob)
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

    refused = await _change_password(octo, current="")

    assert refused.status_code == HTTPStatus.CONFLICT
    assert refused.json()["type"] == "password-not-set"
    methods = await octo.get("/api/v1/me/sign-in-methods")
    assert methods.json()["password"] is False


async def test_a_too_short_new_password_changes_nothing(instance: Instance) -> None:
    """Validation comes before every write: the password, the sessions and any reset
    link are all as they were."""
    await instance.create_first_admin()
    bob = await instance.join("bob")
    made = await instance.client.post("/api/v1/users/bob/password-reset")
    token = httpx2.URL(made.json()["link"]).params["token"]

    refused = await _change_password(bob, new="short")

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert (await bob.get("/api/v1/me")).status_code == HTTPStatus.OK
    assert (await _sign_in(instance, PASSWORD)).status_code == HTTPStatus.OK
    reset = await (await instance.browser()).post(
        "/auth/password-reset", json={"token": token, "password": NEW_PASSWORD}
    )
    assert reset.status_code == HTTPStatus.OK


async def test_changing_a_password_needs_a_signed_in_browser(instance: Instance) -> None:
    await instance.create_first_admin()

    refused = await _change_password(await instance.browser())

    assert refused.status_code == HTTPStatus.UNAUTHORIZED
    assert refused.json()["type"] == "unauthenticated"


async def test_an_api_token_cant_change_a_password(instance: Instance) -> None:
    password = await instance.create_first_admin()
    created = await instance.client.post(
        "/api/v1/api-tokens", json={"label": "ci", "scope": "write"}
    )

    async with httpx2.AsyncClient(
        transport=instance.transport,
        base_url=instance.url,
        headers={"Authorization": f"Bearer {created.json()['token']}"},
    ) as script:
        refused = await _change_password(script, current=password)

    assert refused.status_code == HTTPStatus.UNAUTHORIZED
    assert refused.json()["type"] == "token-not-accepted"
    assert (await _sign_in_as(instance, "ada", password)).status_code == HTTPStatus.OK


async def test_the_new_password_must_differ_from_the_current_one(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    refused = await _change_password(bob, new=PASSWORD)

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert refused.json()["type"] == "password-unchanged"
    assert (await bob.get("/api/v1/me")).status_code == HTTPStatus.OK


async def test_an_account_awaiting_approval_cant_change_its_password(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.open_registration()
    bob = await instance.browser()
    await bob.post("/auth/register", json={"username": "bob", "password": PASSWORD})

    refused = await _change_password(bob)

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert refused.json()["type"] == "awaiting-approval"


# Holding bob's row pauses whichever request first needs it, so the other queues behind.
BOBS_ROW = "SELECT 1 FROM users WHERE username = 'bob' FOR UPDATE"


async def test_a_change_queued_behind_another_finds_the_old_password_gone(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        bob = await instance.join("bob")
        phone = await instance.browser()
        await phone.post("/auth/sign-in", json={"username": "bob", "password": PASSWORD})

        first, second = await race(
            own_database,
            BOBS_ROW,
            lambda: _change_password(bob, new="first new password"),
            lambda: _change_password(phone, new="second new password"),
            at="SELECT users.id",
        )

        assert first.status_code == HTTPStatus.OK, first.text
        assert second.status_code == HTTPStatus.FORBIDDEN, second.text
        assert second.json()["type"] == "current-password-wrong"
        assert (await _sign_in(instance, "first new password")).status_code == HTTPStatus.OK


async def test_a_change_queued_behind_a_reset_link_finds_the_old_password_gone(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        bob = await instance.join("bob")
        made = await instance.client.post("/api/v1/users/bob/password-reset")
        token = httpx2.URL(made.json()["link"]).params["token"]
        elsewhere = await instance.browser()

        reset, change = await race(
            own_database,
            BOBS_ROW,
            lambda: elsewhere.post(
                "/auth/password-reset", json={"token": token, "password": "the admin's choice"}
            ),
            lambda: _change_password(bob),
            at="SELECT users.id",
        )

        assert reset.status_code == HTTPStatus.OK, reset.text
        assert change.status_code == HTTPStatus.FORBIDDEN, change.text
        assert change.json()["type"] == "current-password-wrong"
        assert (await _sign_in(instance, "the admin's choice")).status_code == HTTPStatus.OK


async def test_a_change_queued_behind_a_new_reset_link_voids_it(
    start_instance: StartInstance, own_database: str
) -> None:
    """With a link already out, making a new one and changing the password at once
    don't deadlock."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        bob = await instance.join("bob")
        await instance.client.post("/api/v1/users/bob/password-reset")

        made, change = await race(
            own_database,
            BOBS_ROW,
            lambda: instance.client.post("/api/v1/users/bob/password-reset"),
            lambda: _change_password(bob),
            at="SELECT users.id",
        )

        assert made.status_code == HTTPStatus.CREATED, made.text
        assert change.status_code == HTTPStatus.OK, change.text
        token = httpx2.URL(made.json()["link"]).params["token"]
        reset = await (await instance.browser()).post(
            "/auth/password-reset", json={"token": token, "password": "the admin's choice"}
        )
        assert reset.json()["type"] == "reset-link-invalid"


async def test_a_sign_in_queued_behind_a_change_finds_the_old_password_gone(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        bob = await instance.join("bob")

        change, sign_in = await race(
            own_database,
            BOBS_ROW,
            lambda: _change_password(bob),
            lambda: _sign_in(instance, PASSWORD),
            at="SELECT users.id",
        )

        assert change.status_code == HTTPStatus.OK, change.text
        assert sign_in.status_code == HTTPStatus.UNAUTHORIZED, sign_in.text
        assert sign_in.json()["type"] == "invalid-credentials"


async def test_a_change_queued_behind_deactivation_is_refused(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        bob = await instance.join("bob")

        deactivate, change = await race(
            own_database,
            BOBS_ROW,
            lambda: instance.client.patch("/api/v1/users/bob", json={"status": "deactivated"}),
            lambda: _change_password(bob),
            at="SELECT users.id",
        )

        assert deactivate.status_code == HTTPStatus.OK, deactivate.text
        assert change.status_code == HTTPStatus.FORBIDDEN, change.text
        assert change.json()["type"] == "account-deactivated"
        assert (await bob.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED
