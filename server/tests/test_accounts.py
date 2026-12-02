"""Managing accounts: roles, deactivation, signing out everywhere, and the instance's
last admin."""

from http import HTTPStatus
from typing import TYPE_CHECKING

from conftest import HELLO, PASSWORD, raw_worker, worker_client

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


async def test_an_admin_changes_a_role(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")

    response = await instance.client.patch("/api/v1/users/bob", json={"role": "approver"})

    assert response.json() == {"username": "bob", "role": "approver", "status": "active"}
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
        json={
            "engine": "stub",
            "dev_ref": "patch",
            "base_ref": "main",
            "tc": "10+0.1",
            "games": 12,
        },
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


async def test_a_deactivated_account_can_be_reactivated(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.join("bob")
    await instance.client.patch("/api/v1/users/bob", json={"status": "deactivated"})

    await instance.client.patch("/api/v1/users/bob", json={"status": "active"})
    sign_in = await (await instance.browser()).post(
        "/auth/sign-in", json={"username": "bob", "password": PASSWORD}
    )

    assert sign_in.status_code == HTTPStatus.OK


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
