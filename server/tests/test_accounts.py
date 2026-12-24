"""Managing accounts: roles, deactivation, signing out everywhere, and the instance's
last admin."""

from http import HTTPStatus
from typing import TYPE_CHECKING

from conftest import HELLO, PASSWORD, draft, raw_worker, worker_client

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance


async def test_signing_out_everywhere_ends_every_session(instance: Instance) -> None:
    await instance.create_first_admin()
    phone = await instance.join("bob")
    laptop = await instance.browser()
    await laptop.post("/auth/sign-in", json={"username": "bob", "password": PASSWORD})

    response = await laptop.post("/auth/sign-out-everywhere")

    assert response.status_code == HTTPStatus.NO_CONTENT
    assert (await phone.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED
    assert (await laptop.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED
    assert (await instance.client.get("/api/v1/me")).status_code == HTTPStatus.OK


async def test_signing_out_everywhere_ends_open_event_streams(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    async with instance.events("/api/v1/events", browser=bob) as stream:
        await bob.post("/auth/sign-out-everywhere")

        assert await stream.ended()


async def test_deactivating_ends_the_accounts_open_event_streams(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    test = await instance.create_test("stub", dev_ref="patch", base_ref="main")
    bob = await instance.join("bob")

    async with (
        instance.events("/api/v1/events", browser=bob) as every_test,
        instance.events(f"/api/v1/tests/{test['id']}/events", browser=bob) as one_test,
        instance.events("/api/v1/events") as admins,
    ):
        await instance.client.patch("/api/v1/users/bob", json={"status": "deactivated"})
        await instance.client.post(f"/api/v1/tests/{test['id']}/pause")

        assert await every_test.ended()
        assert await one_test.ended()
        assert (await admins.next_event())["test"]["state"] == "paused"


async def test_an_admin_changes_a_role(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    response = await instance.client.patch("/api/v1/users/bob", json={"role": "approver"})

    assert response.json() == {
        "username": "bob",
        "role": "approver",
        "status": "active",
        "datagen_permission": False,
    }
    assert (await bob.get("/api/v1/me")).json()["role"] == "approver"


async def test_deactivating_ends_sessions_and_refuses_sign_in(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    response = await instance.client.patch("/api/v1/users/bob", json={"status": "deactivated"})
    sign_in = await (await instance.browser()).post(
        "/auth/sign-in", json={"username": "bob", "password": PASSWORD}
    )

    assert response.json()["status"] == "deactivated"
    assert (await bob.get("/api/v1/me")).status_code == HTTPStatus.UNAUTHORIZED
    assert sign_in.status_code == HTTPStatus.FORBIDDEN
    assert sign_in.json()["type"] == "account-deactivated"


async def test_deactivating_revokes_worker_tokens_but_tests_carry_on(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    test = await bob.post(
        "/api/v1/tests",
        json=draft(
            {
                "engine": "stub",
                "dev_ref": "patch",
                "base_ref": "main",
                "tc": "10+0.1",
                "games": 12,
            }
        ),
    )
    token = (await bob.post("/api/v1/worker-tokens", json={"label": "home"})).json()["token"]

    await instance.client.patch("/api/v1/users/bob", json={"status": "deactivated"})
    async with worker_client(instance, token) as worker:
        hello = await worker.post("/worker/hello", json=HELLO)
    async with raw_worker(instance, (await instance.new_worker_token())["token"], 4) as other:
        batch = await other.request_batch()

    assert hello.status_code == HTTPStatus.UNAUTHORIZED
    assert hello.json()["type"] == "token-revoked"
    assert batch is not None
    assert batch["test_id"] == test.json()["id"]


async def test_a_reactivated_account_signs_in_without_its_revoked_tokens(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    await bob.post("/api/v1/worker-tokens", json={"label": "home"})
    await instance.client.patch("/api/v1/users/bob", json={"status": "deactivated"})

    await instance.client.patch("/api/v1/users/bob", json={"status": "active"})
    browser = await instance.browser()
    sign_in = await browser.post("/auth/sign-in", json={"username": "bob", "password": PASSWORD})
    tokens = await browser.get("/api/v1/worker-tokens")

    assert sign_in.status_code == HTTPStatus.OK
    assert tokens.json()["items"] == []


async def test_the_last_active_admin_cant_be_demoted_or_deactivated(instance: Instance) -> None:
    await instance.create_first_admin()
    # An admin who is deactivated doesn't count.
    await instance.join("eve", role="admin")
    await instance.client.patch("/api/v1/users/eve", json={"status": "deactivated"})

    demoted = await instance.client.patch("/api/v1/users/ada", json={"role": "approver"})
    deactivated = await instance.client.patch("/api/v1/users/ada", json={"status": "deactivated"})

    for response in (demoted, deactivated):
        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["type"] == "last-admin"
    assert (await instance.client.get("/api/v1/me")).json()["role"] == "admin"


async def test_an_admin_can_step_down_once_another_exists(instance: Instance) -> None:
    await instance.create_first_admin()
    grace = await instance.join("grace", role="admin")

    response = await instance.client.patch("/api/v1/users/ada", json={"role": "member"})

    assert response.json()["role"] == "member"
    last = await grace.patch("/api/v1/users/grace", json={"role": "member"})
    assert last.json()["type"] == "last-admin"


async def test_pending_status_cant_be_set(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.join("bob")

    response = await instance.client.patch("/api/v1/users/bob", json={"status": "pending"})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
