"""Joining an instance: Invites, open registration with approval, and password resets."""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2

from conftest import PASSWORD

if TYPE_CHECKING:
    from conftest import Instance


def _token(link: str, name: str) -> str:
    return httpx2.URL(link).params[name]


async def _me(browser: httpx2.AsyncClient) -> dict:
    return (await browser.get("/api/v1/me")).json()


async def test_an_invite_joins_with_its_role_and_signs_in(instance: Instance) -> None:
    await instance.create_first_admin()
    created = await instance.client.post("/api/v1/invites", json={"role": "approver"})
    assert created.status_code == HTTPStatus.CREATED, created.text
    link = created.json()["link"]
    assert link.startswith("http://plyforge.test/register?invite=")

    browser = await instance.browser()
    joined = await browser.post(
        "/auth/register",
        json={"username": "grace", "password": PASSWORD, "invite": _token(link, "invite")},
    )

    assert joined.status_code == HTTPStatus.CREATED, joined.text
    assert await _me(browser) == {"username": "grace", "role": "approver", "status": "active"}


async def _register(
    instance: Instance, username: str, invite: str | None = None
) -> tuple[httpx2.AsyncClient, httpx2.Response]:
    browser = await instance.browser()
    body = {"username": username, "password": PASSWORD}
    if invite is not None:
        body["invite"] = invite
    return browser, await browser.post("/auth/register", json=body)


async def _open_registration(instance: Instance) -> None:
    response = await instance.client.patch(
        "/api/v1/instance/settings", json={"open_registration": True}
    )
    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()["open_registration"] is True


async def test_an_invite_works_once(instance: Instance) -> None:
    await instance.create_first_admin()
    token = await instance.invite()
    await _register(instance, "grace", token)

    _, again = await _register(instance, "mallory", token)

    assert again.status_code == HTTPStatus.NOT_FOUND
    assert again.json()["type"] == "invite-invalid"


async def test_an_invite_shows_its_role_until_it_is_used(instance: Instance) -> None:
    await instance.create_first_admin()
    token = await instance.invite("approver")
    browser = await instance.browser()

    preview = await browser.get(f"/auth/invites/{token}")
    await _register(instance, "grace", token)
    after = await browser.get(f"/auth/invites/{token}")

    assert preview.json() == {"role": "approver", "expires_at": "2026-01-08T12:00:00Z"}
    assert after.status_code == HTTPStatus.NOT_FOUND


async def test_an_invite_expires_after_7_days_by_default(instance: Instance) -> None:
    await instance.create_first_admin()
    token = await instance.invite()

    instance.clock.advance(timedelta(days=7))
    _, response = await _register(instance, "grace", token)

    assert response.json()["type"] == "invite-invalid"


async def test_an_invite_can_last_longer(instance: Instance) -> None:
    await instance.create_first_admin()
    token = await instance.invite(expires_in_days=30)

    instance.clock.advance(timedelta(days=29))
    _, response = await _register(instance, "grace", token)

    assert response.status_code == HTTPStatus.CREATED, response.text


async def test_admins_list_unused_invites_and_revoke_them(instance: Instance) -> None:
    await instance.create_first_admin()
    used = await instance.invite("member")
    await instance.invite("approver")
    await _register(instance, "grace", used)

    listed = (await instance.client.get("/api/v1/invites")).json()
    [unused] = listed["items"]
    revoked = await instance.client.delete(f"/api/v1/invites/{unused['id']}")

    assert listed["total"] == 1
    assert unused["role"] == "approver"
    assert unused["created_by"] == "ada"
    assert revoked.status_code == HTTPStatus.NO_CONTENT
    assert (await instance.client.get("/api/v1/invites")).json()["total"] == 0


async def test_a_revoked_invite_stops_working(instance: Instance) -> None:
    await instance.create_first_admin()
    token = await instance.invite()
    [invite] = (await instance.client.get("/api/v1/invites")).json()["items"]
    await instance.client.delete(f"/api/v1/invites/{invite['id']}")

    _, response = await _register(instance, "grace", token)

    assert response.json()["type"] == "invite-invalid"


async def test_registration_is_closed_by_default(instance: Instance) -> None:
    await instance.create_first_admin()
    browser = await instance.browser()

    registration = await browser.get("/auth/registration")
    _, response = await _register(instance, "grace")

    assert registration.json() == {"open": False, "github": False}
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["type"] == "registration-closed"


async def test_closing_registration_again_refuses_new_accounts(instance: Instance) -> None:
    await instance.create_first_admin()
    await _open_registration(instance)

    closed = await instance.client.patch(
        "/api/v1/instance/settings", json={"open_registration": False}
    )
    _, response = await _register(instance, "grace")

    assert closed.json()["open_registration"] is False
    assert (await instance.client.get("/api/v1/instance/settings")).json() == closed.json()
    assert response.json()["type"] == "registration-closed"


async def test_open_registration_makes_a_pending_account_that_can_only_wait(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await _open_registration(instance)

    browser, response = await _register(instance, "grace")
    tests = await browser.get("/api/v1/tests")

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert (await browser.get("/auth/registration")).json() == {"open": True, "github": False}
    assert await _me(browser) == {"username": "grace", "role": "member", "status": "pending"}
    assert tests.status_code == HTTPStatus.FORBIDDEN
    assert tests.json()["type"] == "awaiting-approval"


async def test_a_pending_account_can_sign_in_again_to_wait(instance: Instance) -> None:
    await instance.create_first_admin()
    await _open_registration(instance)
    await _register(instance, "grace")
    browser = await instance.browser()

    response = await browser.post("/auth/sign-in", json={"username": "grace", "password": PASSWORD})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "pending"


async def test_an_admin_approves_a_pending_account_with_a_role(instance: Instance) -> None:
    await instance.create_first_admin()
    await _open_registration(instance)
    browser, _ = await _register(instance, "grace")

    pending = await instance.client.get("/api/v1/users", params={"status": "pending"})
    approved = await instance.client.patch(
        "/api/v1/users/grace", json={"status": "active", "role": "approver"}
    )

    assert [u["username"] for u in pending.json()["items"]] == ["grace"]
    assert approved.json() == {"username": "grace", "role": "approver", "status": "active"}
    assert (await browser.get("/api/v1/tests")).status_code == HTTPStatus.OK


async def test_members_dont_see_pending_accounts(instance: Instance) -> None:
    await instance.create_first_admin()
    member = await instance.join("bob")
    await _open_registration(instance)
    await _register(instance, "grace")

    listed = await member.get("/api/v1/users")

    assert [u["username"] for u in listed.json()["items"]] == ["ada", "bob"]


async def test_rejecting_a_pending_account_deletes_it_so_the_name_is_free(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await _open_registration(instance)
    browser, _ = await _register(instance, "grace")

    rejected = await instance.client.delete("/api/v1/users/grace")
    _, again = await _register(instance, "grace")

    assert rejected.status_code == HTTPStatus.NO_CONTENT
    assert (await browser.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED
    assert again.status_code == HTTPStatus.CREATED


async def test_an_active_account_is_never_deleted(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.join("bob")

    response = await instance.client.delete("/api/v1/users/bob")

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["type"] == "user-not-pending"


async def test_a_taken_username_is_refused_in_any_case(instance: Instance) -> None:
    await instance.create_first_admin()
    token = await instance.invite()

    _, response = await _register(instance, "ADA", token)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["type"] == "username-taken"


async def _reset_link(instance: Instance, username: str) -> str:
    response = await instance.client.post(f"/api/v1/users/{username}/password-reset")
    assert response.status_code == HTTPStatus.CREATED, response.text
    link = response.json()["link"]
    assert link.startswith("http://plyforge.test/reset-password?token=")
    return _token(link, "token")


async def test_a_reset_link_sets_a_new_password_and_ends_other_sessions(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    old_session = await instance.join("bob")
    token = await _reset_link(instance, "bob")
    browser = await instance.browser()

    reset = await browser.post(
        "/auth/password-reset", json={"token": token, "password": "a new password"}
    )
    old_password = await (await instance.browser()).post(
        "/auth/sign-in", json={"username": "bob", "password": PASSWORD}
    )

    assert reset.status_code == HTTPStatus.OK, reset.text
    assert (await _me(browser))["username"] == "bob"
    assert (await old_session.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED
    assert old_password.status_code == HTTPStatus.UNAUTHORIZED


async def test_a_reset_link_works_once(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.join("bob")
    token = await _reset_link(instance, "bob")
    browser = await instance.browser()
    body = {"token": token, "password": "a new password"}
    await browser.post("/auth/password-reset", json=body)

    again = await browser.post("/auth/password-reset", json=body)

    assert again.status_code == HTTPStatus.NOT_FOUND
    assert again.json()["type"] == "reset-link-invalid"


async def test_a_reset_link_lapses_after_a_day(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.join("bob")
    token = await _reset_link(instance, "bob")

    instance.clock.advance(timedelta(days=1))
    response = await (await instance.browser()).post(
        "/auth/password-reset", json={"token": token, "password": "a new password"}
    )

    assert response.json()["type"] == "reset-link-invalid"


async def test_a_new_reset_link_replaces_the_last(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.join("bob")
    first = await _reset_link(instance, "bob")
    await _reset_link(instance, "bob")

    response = await (await instance.browser()).post(
        "/auth/password-reset", json={"token": first, "password": "a new password"}
    )

    assert response.json()["type"] == "reset-link-invalid"
