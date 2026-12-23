"""Worker tokens and the `/worker` protocol's conventions."""

import uuid
from http import HTTPStatus
from importlib.metadata import version
from typing import TYPE_CHECKING

import pytest

from conftest import HELLO, worker_client
from plyforge_protocol import (
    PROTOCOL_VERSION,
    PROTOCOL_VERSION_HEADER,
    SERVER_VERSION_HEADER,
    WORKER_ID_HEADER,
)

if TYPE_CHECKING:
    from conftest import Instance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

# The version the instance reports: its package's, as installed.
SERVER_VERSION = version("plyforge")
# Long enough to hold 32 random bytes after the prefix, so it can't be guessed.
MIN_TOKEN_LENGTH = 40


# HELLO's CPUs, all free.
FREE = {"free": {"threads": 4}, "playing": []}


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


@pytest.mark.parametrize("revoker", ["bob", "ada"])
async def test_the_owner_or_an_admin_revokes_a_worker_token(
    instance: Instance, revoker: str
) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    created = (await bob.post("/api/v1/worker-tokens", json={"label": "home lab"})).json()
    browser = bob if revoker == "bob" else instance.client

    revoked = await browser.delete(f"/api/v1/worker-tokens/{created['id']}")
    again = await browser.delete(f"/api/v1/worker-tokens/{created['id']}")
    async with worker_client(instance, created["token"]) as worker:
        hello = await worker.post("/worker/hello", json=HELLO)

    assert revoked.status_code == HTTPStatus.NO_CONTENT, revoked.text
    assert again.status_code == HTTPStatus.NOT_FOUND
    assert hello.status_code == HTTPStatus.UNAUTHORIZED
    assert hello.json()["type"] == "token-revoked"
    assert (await bob.get("/api/v1/worker-tokens")).json()["items"] == []
    entry = (await instance.client.get("/api/v1/audit")).json()["items"][0]
    assert (entry["action"], entry["actor"]) == ("worker_token.revoked", revoker)
    assert (entry["subject_type"], entry["subject_label"]) == ("worker_token", "home lab")


async def test_a_member_cant_revoke_someone_elses_worker_token(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    carol = await instance.join("carol")
    created = (await bob.post("/api/v1/worker-tokens", json={"label": "home lab"})).json()

    revoked = await carol.delete(f"/api/v1/worker-tokens/{created['id']}")
    again = await bob.delete(f"/api/v1/worker-tokens/{created['id'] + 1}")

    assert revoked.status_code == HTTPStatus.NOT_FOUND
    assert revoked.json()["type"] == "worker-token-not-found"
    assert again.status_code == HTTPStatus.NOT_FOUND
    assert len((await bob.get("/api/v1/worker-tokens")).json()["items"]) == 1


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
        # The version to relaunch as, so a worker can upgrade itself.
        assert response.headers[SERVER_VERSION_HEADER] == SERVER_VERSION


async def test_every_worker_reply_carries_the_server_version(instance: Instance) -> None:
    """A worker sees an instance upgrade on whatever call comes next, refused or not."""
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

    async with worker_client(instance, token) as worker:
        hello = await worker.post("/worker/hello", json=HELLO)
        offer = await worker.post("/worker/batch", json=FREE)
        missing = await worker.post("/worker/batch/1/report", json={})

    assert hello.json()["server_version"] == SERVER_VERSION
    for response in (hello, offer, missing):
        assert response.headers[SERVER_VERSION_HEADER] == SERVER_VERSION, response.text


async def test_a_batch_request_before_hello_is_refused(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

    async with worker_client(instance, token) as worker:
        response = await worker.post("/worker/batch", json=FREE)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["type"] == "hello-required"


async def test_with_no_work_the_worker_is_told_when_to_ask_again(instance: Instance) -> None:
    await instance.create_first_admin()
    token = (await instance.new_worker_token())["token"]

    async with worker_client(instance, token) as worker:
        await worker.post("/worker/hello", json=HELLO)
        response = await worker.post("/worker/batch", json=FREE)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["batch"] is None
    assert response.json()["retry_after"] > 0


async def test_the_worker_protocol_is_not_in_the_public_schema(instance: Instance) -> None:
    await instance.create_first_admin()
    schema = (await instance.client.get("/api/v1/openapi.json")).json()

    assert not [path for path in schema["paths"] if path.startswith("/worker")]
