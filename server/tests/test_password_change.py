"""Changing your own password from Account."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from conftest import PASSWORD
from plyforge.db import Database

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from sqlalchemy.ext.asyncio import AsyncConnection

    from conftest import Instance, StartInstance

NEW_PASSWORD = "a brand new password"  # noqa: S105  # test accounts only


async def _sign_in(instance: Instance, password: str) -> httpx2.Response:
    browser = await instance.browser()
    return await browser.post("/auth/sign-in", json={"username": "bob", "password": password})


async def _change(
    browser: httpx2.AsyncClient, current: str = PASSWORD, new: str = NEW_PASSWORD
) -> httpx2.Response:
    return await browser.post(
        "/auth/password", json={"current_password": current, "new_password": new}
    )


async def test_changing_the_password_signs_in_with_the_new_one_only(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    changed = await _change(bob)

    assert changed.status_code == HTTPStatus.OK, changed.text
    assert changed.json()["username"] == "bob"
    assert (await _sign_in(instance, NEW_PASSWORD)).status_code == HTTPStatus.OK
    assert (await _sign_in(instance, PASSWORD)).status_code == HTTPStatus.UNAUTHORIZED


async def test_a_wrong_current_password_changes_nothing(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    refused = await _change(bob, current="not my password")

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

    await _change(bob)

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

    await _change(bob)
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

    refused = await _change(octo, current="")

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

    refused = await _change(bob, new="short")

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

    refused = await _change(bob)

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert refused.json()["type"] == "awaiting-approval"


async def _signed_in_as_bob(instance: Instance) -> httpx2.AsyncClient:
    browser = await instance.browser()
    signed_in = await browser.post("/auth/sign-in", json={"username": "bob", "password": PASSWORD})
    assert signed_in.status_code == HTTPStatus.OK, signed_in.text
    return browser


async def test_changes_at_once_with_the_old_password_let_only_one_through(
    start_instance: StartInstance, own_database: str
) -> None:
    """Every change but the first finds the old password no longer works."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        await instance.join("bob")
        browsers = [await _signed_in_as_bob(instance) for _ in range(4)]
        responses: dict[str, httpx2.Response] = {}

        async def change(browser: httpx2.AsyncClient, new: str) -> None:
            responses[new] = await _change(browser, new=new)

        with anyio.fail_after(10):
            async with anyio.create_task_group() as tasks:
                for number, browser in enumerate(browsers):
                    tasks.start_soon(change, browser, f"new password {number}")

        [winner] = [new for new, r in responses.items() if r.status_code == HTTPStatus.OK]
        losers = [r for new, r in responses.items() if new != winner]
        assert {r.json()["type"] for r in losers} <= {"current-password-wrong", "unauthenticated"}
        signs_in = [new for new in responses if (await _sign_in(instance, new)).is_success]
        assert signs_in == [winner]


async def _waiting_on_locks(connection: AsyncConnection, count: int) -> None:
    """Wait until `count` requests are blocked on a row lock in this database."""
    query = text(
        "SELECT count(*) FROM pg_stat_activity"
        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    with anyio.fail_after(10):
        while True:
            waiting = await connection.scalar(query)
            # Postgres keeps one snapshot of pg_stat_activity per transaction.
            await connection.rollback()
            if waiting >= count:
                return
            await anyio.sleep(0.01)


async def _queue_behind(
    own_database: str,
    first: Callable[[], Coroutine[object, object, None]],
    second: Callable[[], Coroutine[object, object, None]],
) -> None:
    """Run `first`, then `second`, so that `second` queues behind `first`: the test holds
    bob's row until both are waiting on a lock."""
    engine = create_async_engine(own_database, poolclass=NullPool)
    try:
        async with engine.connect() as holder, engine.connect() as watcher:
            await holder.execute(text("SELECT id FROM users WHERE username = 'bob' FOR UPDATE"))
            with anyio.fail_after(10):
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(first)
                    await _waiting_on_locks(watcher, 1)
                    tasks.start_soon(second)
                    await _waiting_on_locks(watcher, 2)
                    await holder.rollback()
    finally:
        await engine.dispose()


async def test_a_change_queued_behind_a_reset_link_finds_the_old_password_gone(
    start_instance: StartInstance, own_database: str
) -> None:
    """The reset stalls holding its link, and the change queues behind it."""
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        bob = await instance.join("bob")
        made = await instance.client.post("/api/v1/users/bob/password-reset")
        token = httpx2.URL(made.json()["link"]).params["token"]
        elsewhere = await instance.browser()
        responses: dict[str, httpx2.Response] = {}

        async def reset() -> None:
            responses["reset"] = await elsewhere.post(
                "/auth/password-reset", json={"token": token, "password": "the admin's choice"}
            )

        async def change() -> None:
            responses["change"] = await _change(bob)

        await _queue_behind(own_database, reset, change)

        assert responses["reset"].status_code == HTTPStatus.OK, responses["reset"].text
        assert responses["change"].status_code == HTTPStatus.FORBIDDEN, responses["change"].text
        assert responses["change"].json()["type"] == "current-password-wrong"
        assert (await _sign_in(instance, "the admin's choice")).status_code == HTTPStatus.OK


async def test_a_change_queued_behind_deactivation_is_refused(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        bob = await instance.join("bob")
        responses: dict[str, httpx2.Response] = {}

        async def deactivate() -> None:
            responses["deactivate"] = await instance.client.patch(
                "/api/v1/users/bob", json={"status": "deactivated"}
            )

        async def change() -> None:
            responses["change"] = await _change(bob)

        await _queue_behind(own_database, deactivate, change)

        assert responses["deactivate"].status_code == HTTPStatus.OK, responses["deactivate"].text
        assert responses["change"].status_code == HTTPStatus.FORBIDDEN, responses["change"].text
        assert responses["change"].json()["type"] == "account-deactivated"
        assert (await bob.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED
