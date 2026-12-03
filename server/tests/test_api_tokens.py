"""API tokens: labelled secrets members script the instance with.

A read token may only GET, event streams included. A write token acts as its member
with their role as it is now. No token may manage tokens or sign-in methods, and API
tokens work only on `/api/v1`.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2
import pytest

from conftest import HELLO, draft, worker_client

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from sse_client import EventStream
    from stub_engine import StubEngineRepo

    from conftest import Instance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

HIGH = 5
TEST = {"engine": "stub", "dev_ref": "patch", "base_ref": "main", "tc": "10+0.1", "games": 12}


async def _new_token(browser: httpx2.AsyncClient, **body: object) -> dict:
    response = await browser.post("/api/v1/api-tokens", json={"label": "ci", **body})
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()


def _scripted(instance: Instance, secret: str) -> httpx2.AsyncClient:
    """A script calling the instance with an API token: no cookie, no CSRF header."""
    return httpx2.AsyncClient(
        transport=instance.transport,
        base_url=instance.url,
        headers={"Authorization": f"Bearer {secret}"},
    )


async def test_a_token_is_shown_once_and_signs_its_member_in(instance: Instance) -> None:
    await instance.create_first_admin()

    created = await _new_token(instance.client, scope="read")
    async with _scripted(instance, created["token"]) as script:
        me = await script.get("/api/v1/me")
    listed = (await instance.client.get("/api/v1/api-tokens")).json()["items"]

    assert created["token"].startswith("plf_")
    assert me.status_code == HTTPStatus.OK, me.text
    assert me.json()["username"] == "ada"
    assert [(t["label"], t["scope"]) for t in listed] == [("ci", "read")]
    assert "token" not in listed[0]
    assert listed[0]["last_used_at"] == instance.clock.now().isoformat().replace("+00:00", "Z")


async def test_a_read_token_may_get_and_follow_events_but_change_nothing(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    secret = (await _new_token(instance.client, scope="read"))["token"]
    test_id = (await instance.create_test("stub", dev_ref="patch", base_ref="main"))["id"]
    signed_out = await instance.browser()

    async with _scripted(instance, secret) as script:
        test = await script.get(f"/api/v1/tests/{test_id}")
        created = await script.post("/api/v1/tests", json=draft(TEST))
        paused = await script.post(f"/api/v1/tests/{test_id}/pause")
    async with instance.events(
        f"/api/v1/tests/{test_id}/events",
        headers={"Authorization": f"Bearer {secret}"},
        browser=signed_out,
    ) as stream:
        await instance.client.post(f"/api/v1/tests/{test_id}/pause")
        event = await stream.next_event()

    assert test.status_code == HTTPStatus.OK, test.text
    assert created.status_code == HTTPStatus.FORBIDDEN
    assert created.json()["type"] == "token-read-only"
    assert paused.status_code == HTTPStatus.FORBIDDEN
    assert event["test"]["state"] == "paused"


async def test_a_write_token_acts_with_its_members_role_as_it_is_now(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    test_id = (await instance.create_test("stub", dev_ref="patch", base_ref="main"))["id"]
    vic = await instance.join("vic", role="approver")
    secret = (await _new_token(vic, scope="write"))["token"]

    async with _scripted(instance, secret) as script:
        as_approver = await script.patch(f"/api/v1/tests/{test_id}", json={"priority": HIGH})
        await instance.client.patch("/api/v1/users/vic", json={"role": "member"})
        as_member = await script.patch(f"/api/v1/tests/{test_id}", json={"priority": 1})

    assert as_approver.status_code == HTTPStatus.OK, as_approver.text
    assert as_approver.json()["priority"] == HIGH
    assert as_member.status_code == HTTPStatus.FORBIDDEN
    assert as_member.json()["type"] == "test-forbidden"


def _iso(instance: Instance, after: timedelta) -> str:
    return (instance.clock.now() + after).isoformat().replace("+00:00", "Z")


async def test_a_token_expires_after_90_days_unless_told_otherwise(instance: Instance) -> None:
    await instance.create_first_admin()
    token = await _new_token(instance.client, scope="read")
    expires_at = _iso(instance, timedelta(days=90))

    async with _scripted(instance, token["token"]) as script:
        instance.clock.advance(timedelta(days=90) - timedelta(seconds=1))
        last_day = await script.get("/api/v1/me")
        instance.clock.advance(timedelta(seconds=1))
        expired = await script.get("/api/v1/me")

    assert token["expires_at"] == expires_at
    assert last_day.status_code == HTTPStatus.OK
    assert expired.status_code == HTTPStatus.UNAUTHORIZED
    assert expired.json()["type"] == "token-invalid"


@pytest.mark.parametrize("days", [30, 365, None])
async def test_a_token_may_last_30_or_365_days_or_never_expire(
    instance: Instance, days: int | None
) -> None:
    await instance.create_first_admin()

    token = await _new_token(instance.client, scope="read", expires_in_days=days)

    assert token["expires_at"] == (None if days is None else _iso(instance, timedelta(days)))


async def test_no_other_lifetime_is_offered(instance: Instance) -> None:
    await instance.create_first_admin()

    response = await instance.client.post(
        "/api/v1/api-tokens", json={"label": "ci", "scope": "read", "expires_in_days": 7}
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT


@pytest.mark.parametrize("revoker", ["bob", "ada"])
async def test_the_owner_or_an_admin_revokes_a_token(instance: Instance, revoker: str) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    token = await _new_token(bob, scope="read")
    browser = bob if revoker == "bob" else instance.client

    revoked = await browser.delete(f"/api/v1/api-tokens/{token['id']}")
    async with _scripted(instance, token["token"]) as script:
        me = await script.get("/api/v1/me")

    assert revoked.status_code == HTTPStatus.NO_CONTENT, revoked.text
    assert me.status_code == HTTPStatus.UNAUTHORIZED
    assert (await bob.get("/api/v1/api-tokens")).json()["items"] == []


async def test_a_member_cant_revoke_someone_elses_token(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    carol = await instance.join("carol")
    token = await _new_token(bob, scope="read")

    revoked = await carol.delete(f"/api/v1/api-tokens/{token['id']}")

    assert revoked.status_code == HTTPStatus.NOT_FOUND
    assert revoked.json()["type"] == "api-token-not-found"
    assert len((await bob.get("/api/v1/api-tokens")).json()["items"]) == 1


async def test_an_admin_lists_a_members_tokens_to_revoke_them(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    carol = await instance.join("carol")
    await _new_token(bob, scope="write", label="deploy")

    by_admin = await instance.client.get("/api/v1/api-tokens", params={"username": "bob"})
    by_member = await carol.get("/api/v1/api-tokens", params={"username": "bob"})

    assert [t["label"] for t in by_admin.json()["items"]] == ["deploy"]
    assert by_member.status_code == HTTPStatus.FORBIDDEN
    assert by_member.json()["type"] == "admin-only"


async def _forbidden_actions(script: httpx2.AsyncClient, token_id: int) -> list[httpx2.Response]:
    """Managing tokens or sign-in methods, which no API token may do."""
    return [
        await script.post("/api/v1/api-tokens", json={"label": "more", "scope": "write"}),
        await script.delete(f"/api/v1/api-tokens/{token_id}"),
        await script.post("/api/v1/worker-tokens", json={"label": "more"}),
    ]


async def test_no_token_may_manage_tokens_even_an_admins_write_token(instance: Instance) -> None:
    await instance.create_first_admin()
    token = await _new_token(instance.client, scope="write")

    async with _scripted(instance, token["token"]) as script:
        responses = await _forbidden_actions(script, token["id"])
        still_works = await script.get("/api/v1/me")

    assert [r.status_code for r in responses] == [HTTPStatus.FORBIDDEN] * 3
    assert {r.json()["type"] for r in responses} == {"session-required"}
    assert still_works.status_code == HTTPStatus.OK
    assert (await instance.client.get("/api/v1/worker-tokens")).json()["items"] == []


async def test_api_tokens_work_only_on_the_api_so_never_on_sign_in_methods(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.enable_github()
    secret = (await _new_token(instance.client, scope="write"))["token"]

    async with _scripted(instance, secret) as script:
        responses = [
            await script.post("/auth/github/link"),
            await script.delete("/auth/github"),
            await script.post("/auth/sign-out-everywhere"),
        ]

    assert [r.status_code for r in responses] == [HTTPStatus.UNAUTHORIZED] * 3
    assert {r.json()["type"] for r in responses} == {"token-not-accepted"}


async def test_worker_tokens_and_api_tokens_each_work_only_where_they_belong(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    api_secret = (await _new_token(instance.client, scope="write"))["token"]
    worker_secret = (await instance.new_worker_token())["token"]

    async with _scripted(instance, worker_secret) as script:
        worker_on_api = await script.get("/api/v1/me")
    async with worker_client(instance, api_secret) as worker:
        api_on_worker = await worker.post("/worker/hello", json=HELLO)

    assert worker_on_api.status_code == HTTPStatus.UNAUTHORIZED
    assert worker_on_api.json()["type"] == "token-invalid"
    assert api_on_worker.status_code == HTTPStatus.UNAUTHORIZED
    assert api_on_worker.json()["type"] == "token-revoked"


async def test_deactivating_an_account_revokes_its_tokens_for_good(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    secret = (await _new_token(bob, scope="read"))["token"]

    await instance.client.patch("/api/v1/users/bob", json={"status": "deactivated"})
    await instance.client.patch("/api/v1/users/bob", json={"status": "active"})
    async with _scripted(instance, secret) as script:
        me = await script.get("/api/v1/me")
    listed = await instance.client.get("/api/v1/api-tokens", params={"username": "bob"})

    assert me.status_code == HTTPStatus.UNAUTHORIZED
    assert listed.json()["items"] == []


def _events_with(
    instance: Instance, path: str, secret: str, browser: httpx2.AsyncClient
) -> AbstractAsyncContextManager[EventStream]:
    """An event stream a script opens with an API token, with no session cookie."""
    return instance.events(path, headers={"Authorization": f"Bearer {secret}"}, browser=browser)


async def test_revoking_a_token_ends_the_event_streams_open_with_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    test_id = (await instance.create_test("stub", dev_ref="patch", base_ref="main"))["id"]
    revoked = await _new_token(instance.client, scope="read")
    kept = (await _new_token(instance.client, scope="read", label="other"))["token"]
    signed_out = await instance.browser()

    async with (
        _events_with(instance, "/api/v1/events", revoked["token"], signed_out) as every_test,
        _events_with(
            instance, f"/api/v1/tests/{test_id}/events", revoked["token"], signed_out
        ) as one_test,
        _events_with(instance, "/api/v1/events", kept, signed_out) as other_token,
    ):
        await instance.client.delete(f"/api/v1/api-tokens/{revoked['id']}")
        await instance.client.post(f"/api/v1/tests/{test_id}/pause")

        assert await every_test.ended()
        assert await one_test.ended()
        assert (await other_token.next_event())["test"]["state"] == "paused"


async def test_deactivating_an_account_ends_its_tokens_event_streams(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    secret = (await _new_token(bob, scope="read"))["token"]
    signed_out = await instance.browser()

    async with _events_with(instance, "/api/v1/events", secret, signed_out) as stream:
        await instance.client.patch("/api/v1/users/bob", json={"status": "deactivated"})

        assert await stream.ended()


async def test_last_used_is_kept_to_the_minute_rather_than_written_on_every_call(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    secret = (await _new_token(instance.client, scope="read"))["token"]

    async def last_used() -> str:
        [token] = (await instance.client.get("/api/v1/api-tokens")).json()["items"]
        return token["last_used_at"]

    async with _scripted(instance, secret) as script:
        await script.get("/api/v1/me")
        first = await last_used()
        instance.clock.advance(timedelta(seconds=59))
        await script.get("/api/v1/me")
        within_a_minute = await last_used()
        instance.clock.advance(timedelta(seconds=1))
        await script.get("/api/v1/me")
        a_minute_on = await last_used()

    assert first == "2026-01-01T12:00:00Z"
    assert within_a_minute == first
    assert a_minute_on == "2026-01-01T12:01:00Z"
