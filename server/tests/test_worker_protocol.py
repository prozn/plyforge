"""Worker tokens and the `/worker` protocol's conventions."""

import uuid
from http import HTTPStatus
from typing import TYPE_CHECKING

from conftest import HELLO, worker_client
from plyforge_protocol import PROTOCOL_VERSION, PROTOCOL_VERSION_HEADER, WORKER_ID_HEADER

if TYPE_CHECKING:
    from conftest import Instance

# Long enough to hold 32 random bytes after the prefix, so it can't be guessed.
MIN_TOKEN_LENGTH = 40


async def test_a_member_creates_a_labelled_worker_token_shown_once(instance: Instance) -> None:
    await instance.create_first_admin()

    created = await instance.new_worker_token(label="home lab")

    assert created["label"] == "home lab"
    assert created["token"].startswith("plfw_")
    assert len(created["token"]) > MIN_TOKEN_LENGTH
    listed = (await instance.client.get("/api/v1/worker-tokens")).json()
    assert listed["total"] == 1
    assert listed["items"][0]["label"] == "home lab"
    assert "token" not in listed["items"][0]


async def test_a_worker_says_hello_with_its_token(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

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
        headers={
            WORKER_ID_HEADER: str(uuid.uuid4()),
            PROTOCOL_VERSION_HEADER: str(PROTOCOL_VERSION),
        },
    )

    assert response.status_code == HTTPStatus.UNAUTHORIZED


async def test_another_protocol_version_must_upgrade(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

    for other_version in (PROTOCOL_VERSION - 1, PROTOCOL_VERSION + 1):
        async with worker_client(instance, token, protocol_version=other_version) as worker:
            response = await worker.post("/worker/hello", json=HELLO)

        assert response.status_code == HTTPStatus.UPGRADE_REQUIRED
        assert response.json()["type"] == "upgrade-required"


async def test_a_batch_request_before_hello_is_refused(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

    async with worker_client(instance, token) as worker:
        response = await worker.post("/worker/batch")

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["type"] == "hello-required"


async def test_with_no_work_the_worker_is_told_when_to_ask_again(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

    async with worker_client(instance, token) as worker:
        await worker.post("/worker/hello", json=HELLO)
        response = await worker.post("/worker/batch")

    assert response.status_code == HTTPStatus.OK
    assert response.json()["batch"] is None
    assert response.json()["retry_after"] > 0


async def test_the_worker_protocol_is_not_in_the_public_schema(instance: Instance) -> None:
    schema = (await instance.client.get("/api/v1/openapi.json")).json()

    assert not [path for path in schema["paths"] if path.startswith("/worker")]
