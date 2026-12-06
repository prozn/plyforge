"""Workers build each side with the Network its test snapshotted.

A Batch lists each side's Network among its `files`, and each side's `BuildSpec` names
its Network and the make variable its Build profile sets to the Network's path. A
worker fetches it like a Book from `GET /worker/files/{sha256}`, which serves a file
only while a live Book or Network names it.
"""

import hashlib
import logging
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from file_hook import FileHook
from stub_engine import WRONG_NETWORK
from test_networks import delete_network, upload

from conftest import raw_worker

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker

pytestmark = pytest.mark.anyio

MAIN = b"main weights"
NEXT = b"next weights"
MAIN_SHA = hashlib.sha256(MAIN).hexdigest()
NEXT_SHA = hashlib.sha256(NEXT).hexdigest()


async def _networks(instance: Instance, engine: str = "stub", **files: bytes) -> None:
    """Upload each of `files` to `engine`'s Networks, by name."""
    for name, content in files.items():
        response = await upload(instance.client, content, engine=engine, name=name)
        assert response.status_code == HTTPStatus.CREATED, response.text


async def _blocks(instance: Instance, test_id: int) -> list[dict | None]:
    response = await instance.client.get(f"/api/v1/tests/{test_id}/workers")
    assert response.status_code == HTTPStatus.OK, response.text
    return [row["block"] for row in response.json()["workers"]]


async def _state(instance: Instance, test_id: int) -> str:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()["state"]


async def test_a_batch_lists_each_sides_network_and_says_whose_it_is(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _networks(instance, Main=MAIN, Next=NEXT)
    await instance.create_test(
        "stub", dev_ref="patch", base_ref="main", dev_network=NEXT_SHA, base_network=MAIN_SHA
    )
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch(bench=False)

    assert batch is not None
    assert sorted(batch["files"]) == sorted([NEXT_SHA, MAIN_SHA])
    assert batch["dev"]["network"] == {"sha256": NEXT_SHA, "make_variable": "EVALFILE"}
    assert batch["base"]["network"] == {"sha256": MAIN_SHA, "make_variable": "EVALFILE"}


async def test_a_side_with_no_network_or_whose_profile_sets_none_lists_none_for_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Dev's profile sets no variable, as for an engine that bundles its own, so Dev
    plays with no Network though one was chosen; Base chose none."""
    await instance.register_stub_engine(stub_engine)
    await _networks(instance, Main=MAIN)
    bundled = await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={"name": "bundled", "build_dir": "src", "network_make_variable": None},
    )
    assert bundled.status_code == HTTPStatus.CREATED, bundled.text
    await instance.create_test(
        "stub",
        dev_ref="patch",
        base_ref="main",
        dev_network=MAIN_SHA,
        dev_profile="bundled",
        base_network=None,
    )
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch(bench=False)

    assert batch is not None
    assert batch["files"] == []
    assert (batch["dev"]["network"], batch["base"]["network"]) == (None, None)


async def test_a_worker_downloads_a_live_networks_file_but_never_a_deleted_ones(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    """Main's only row is deleted, though its file stayed; Next's file backs a live
    Network of Other and a deleted one of the stub, so it is still served."""
    await instance.register_stub_engine(stub_engine)
    await instance.register_engine(stub_engine.url, name="Other")
    await _networks(instance, Main=MAIN, Next=NEXT)
    await _networks(instance, "other", Shared=NEXT)
    await delete_network(connection, "Main")
    await delete_network(connection, "Next")
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=1) as worker:
        shared = await worker.client.get(
            f"/worker/files/{NEXT_SHA}", headers={"Accept-Encoding": "identity"}
        )
        deleted = await worker.client.get(f"/worker/files/{MAIN_SHA}")

    assert shared.status_code == HTTPStatus.OK, shared.text
    assert shared.content == NEXT
    assert instance.networks_dir.joinpath(MAIN_SHA).is_file()
    assert deleted.status_code == HTTPStatus.NOT_FOUND
    assert deleted.json()["type"] == "file-not-found"


async def test_a_file_failure_naming_a_sides_network_blocks_the_worker(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _networks(instance, Main=MAIN)
    test = await instance.create_test(
        "stub", dev_ref="patch", base_ref="main", dev_network=None, base_network=MAIN_SHA
    )
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch(bench=False)
        assert batch is not None
        response = await worker.client.post(
            f"/worker/batch/{batch['id']}/failure",
            json={"file": MAIN_SHA, "error": "SHA-256 mismatch"},
        )

    assert response.status_code == HTTPStatus.OK, response.text
    [block] = await _blocks(instance, test["id"])
    assert block is not None
    assert (block["reason"], block["file"]) == ("file_failed", MAIN_SHA)


async def test_the_real_worker_builds_each_side_with_its_network(
    instance: Instance,
    stub_engine: StubEngineRepo,
    start_worker: StartWorker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Each commit's Makefile checks what arrives as EVALFILE. One scenario for the
    worker's build paths: sides with different Networks; a side whose profile sets no
    variable, though a Network was chosen for it; a cached binary reused with the same Network; and
    the same commit and profile with another Network built afresh, rather than taken
    from the cache, so its Makefile refuses it."""
    caplog.set_level(logging.INFO, logger="plyforge_worker.builds")
    next_sha = stub_engine.commit(bench=101, message="Next", branch="next-net", network=NEXT)
    main_sha = stub_engine.commit(bench=102, message="Main", branch="main-net", network=MAIN)
    stub_engine.commit(bench=103, message="Bundled", branch="bundled", network="unset")
    await instance.register_stub_engine(stub_engine)
    await _networks(instance, Main=MAIN, Next=NEXT)
    bundled = await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={"name": "bundled", "build_dir": "src", "network_make_variable": None},
    )
    assert bundled.status_code == HTTPStatus.CREATED, bundled.text
    token = (await instance.new_worker_token())["token"]

    def builds() -> list[str]:
        return [r.getMessage() for r in caplog.records if r.getMessage().startswith("Building")]

    async with start_worker(token, threads=1) as worker:
        apart = await instance.create_test(
            "stub",
            dev_ref="next-net",
            base_ref="main-net",
            dev_network=NEXT_SHA,
            base_network=MAIN_SHA,
        )
        assert await worker.work_once() is None
        built_apart = builds()
        none = await instance.create_test(
            "stub",
            dev_ref="next-net",
            base_ref="bundled",
            dev_network=NEXT_SHA,
            base_network=MAIN_SHA,
            base_profile="bundled",
        )
        assert await worker.work_once() is None
        built_none = builds()[len(built_apart) :]
        other = await instance.create_test(
            "stub",
            dev_ref="next-net",
            base_ref="main-net",
            dev_network=MAIN_SHA,
            base_network=MAIN_SHA,
        )
        assert await worker.work_once() is None

    assert [m.split(" at ")[1][:12] for m in built_apart] == [next_sha[:12], main_sha[:12]]
    for test in (apart, none):
        assert await _blocks(instance, test["id"]) == [None]
        assert await _state(instance, test["id"]) == "finished"
    # Dev's binary came from the cache; only Base's bundled build was new.
    assert [m.split(" at ")[1][:12] for m in built_none] == [stub_engine.sha("bundled")[:12]]
    workers = f"/api/v1/tests/{other['id']}/workers"
    [row] = (await instance.client.get(workers)).json()["workers"]
    assert (row["block"]["reason"], row["block"]["side"]) == ("build_failed", "dev")
    log = await instance.client.get(f"{workers}/{row['id']}/build-log")
    assert f"{WRONG_NETWORK}: EVALFILE=" in log.json()["log"]


async def test_a_network_whose_hash_never_matches_blocks_the_real_worker(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _networks(instance, Main=MAIN)
    test = await instance.create_test(
        "stub", dev_ref="patch", base_ref="main", dev_network=None, base_network=MAIN_SHA
    )
    token = (await instance.new_worker_token())["token"]
    hook = FileHook(instance.transport, tamper=lambda _n, body: body + b"!")

    async with start_worker(token, threads=1, transport=hook) as worker:
        assert await worker.work_once() is None  # given a Batch, then Blocked

    assert hook.downloads == 2  # noqa: PLR2004  # tried once more, then gave up
    [block] = await _blocks(instance, test["id"])
    assert block is not None
    assert (block["reason"], block["file"]) == ("file_failed", MAIN_SHA)
    assert await _state(instance, test["id"]) == "running"
