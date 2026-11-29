"""Worker tokens and the `/worker` protocol's conventions."""

import uuid
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx

from plyforge_protocol import PROTOCOL_VERSION, PROTOCOL_VERSION_HEADER, WORKER_ID_HEADER

if TYPE_CHECKING:
    from conftest import Instance

HELLO = {
    "name": "box-1",
    "version": "0.1.0",
    "capabilities": {"os": "linux", "arch": "x86_64", "threads": 4},
}


async def new_worker_token(instance: Instance, label: str = "home lab") -> dict:
    response = await instance.client.post("/api/v1/worker-tokens", json={"label": label})
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()


def worker_client(
    instance: Instance,
    token: str,
    worker_id: uuid.UUID | None = None,
    protocol_version: int = PROTOCOL_VERSION,
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=instance.transport,
        base_url=instance.url,
        headers={
            "Authorization": f"Bearer {token}",
            WORKER_ID_HEADER: str(worker_id or uuid.uuid4()),
            PROTOCOL_VERSION_HEADER: str(protocol_version),
        },
    )


async def test_a_member_creates_a_labelled_worker_token_shown_once(instance: Instance) -> None:
    await instance.create_first_admin()

    created = await new_worker_token(instance, label="home lab")

    assert created["label"] == "home lab"
    assert created["token"].startswith("plfw_")
    assert len(created["token"]) > 40  # noqa: PLR2004  # enough entropy to be unguessable
    listed = (await instance.client.get("/api/v1/worker-tokens")).json()
    assert listed["total"] == 1
    assert listed["items"][0]["label"] == "home lab"
    assert "token" not in listed["items"][0]


async def test_a_worker_says_hello_with_its_token(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await new_worker_token(instance))["token"]

    async with worker_client(instance, token) as worker:
        response = await worker.post("/worker/hello", json=HELLO)

    assert response.status_code == HTTPStatus.OK, response.text
    welcome = response.json()
    assert welcome["protocol_version"] == PROTOCOL_VERSION
    assert welcome["server_version"]
    assert welcome["retry_after"] > 0
    tokens = (await instance.client.get("/api/v1/worker-tokens")).json()["items"]
    assert tokens[0]["last_used_at"] is not None


async def test_an_unknown_token_is_refused(instance: Instance) -> None:
    async with worker_client(instance, "plfw_not-a-token") as worker:
        response = await worker.post("/worker/hello", json=HELLO)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["type"] == "token-revoked"


async def test_a_session_cookie_is_no_worker_token(instance: Instance) -> None:
    await instance.create_first_admin()

    response = await instance.client.post(
        "/worker/hello",
        json=HELLO,
        headers={WORKER_ID_HEADER: str(uuid.uuid4()), PROTOCOL_VERSION_HEADER: "1"},
    )

    assert response.status_code == HTTPStatus.UNAUTHORIZED


async def test_another_protocol_version_must_upgrade(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await new_worker_token(instance))["token"]

    async with worker_client(instance, token, protocol_version=PROTOCOL_VERSION + 1) as worker:
        response = await worker.post("/worker/hello", json=HELLO)

    assert response.status_code == HTTPStatus.UPGRADE_REQUIRED
    assert response.json()["type"] == "upgrade-required"


async def test_a_batch_request_before_hello_is_refused(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await new_worker_token(instance))["token"]

    async with worker_client(instance, token) as worker:
        response = await worker.post("/worker/batch")

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["type"] == "hello-required"


async def test_with_no_work_the_worker_is_told_when_to_ask_again(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await new_worker_token(instance))["token"]

    async with worker_client(instance, token) as worker:
        await worker.post("/worker/hello", json=HELLO)
        response = await worker.post("/worker/batch")

    assert response.status_code == HTTPStatus.OK
    assert response.json()["batch"] is None
    assert response.json()["retry_after"] > 0


async def test_the_worker_protocol_is_not_in_the_public_schema(instance: Instance) -> None:
    schema = (await instance.client.get("/api/v1/openapi.json")).json()

    assert not [path for path in schema["paths"] if path.startswith("/worker")]
