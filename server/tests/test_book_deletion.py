"""Deleting Books: refused while anything live uses them, and undone by adding the same
plain text again, which restores the same Book."""

import gzip
import hashlib
from contextlib import asynccontextmanager
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from unittest.mock import ANY

import anyio
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from test_books import EPD, PGN, upload

from conftest import draft, raw_worker
from plyforge.db import Database

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

    import httpx2
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartInstance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

EPD_SHA = hashlib.sha256(EPD).hexdigest()


async def _delete(browser: httpx2.AsyncClient, sha256: str = EPD_SHA) -> httpx2.Response:
    return await browser.delete(f"/api/v1/books/{sha256}")


async def test_the_member_who_added_a_book_deletes_it_and_its_row_stays(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    member = await instance.join("bea")
    added = (await upload(member, EPD, name="Three moves")).json()
    instance.clock.advance(timedelta(hours=1))

    response = await _delete(member)

    assert response.status_code == HTTPStatus.OK, response.text
    deleted = {
        **added,
        "state": "deleted",
        "deleted_by": "bea",
        "deleted_at": "2026-01-01T13:00:00Z",
    }
    assert response.json() == deleted
    assert not instance.books_dir.joinpath(EPD_SHA).exists()
    # Old tests still show what they used, so the Book stays listed.
    assert (await member.get(f"/api/v1/books/{EPD_SHA}")).json() == deleted
    assert (await member.get("/api/v1/books")).json()["items"] == [deleted]
    entry = (await instance.client.get("/api/v1/audit")).json()["items"][0]
    subject = (entry["subject_type"], entry["subject_id"], entry["subject_label"])
    assert (entry["action"], entry["actor"]) == ("book.deleted", "bea")
    assert subject == ("book", EPD_SHA, "Three moves")
    assert entry["details"] == {"state": {"from": "live", "to": "deleted"}}


async def test_another_member_may_not_delete_a_book(instance: Instance) -> None:
    await instance.create_first_admin()
    adder = await instance.join("bea")
    other = await instance.join("cy")
    await upload(adder, EPD)

    response = await _delete(other)

    assert response.status_code == HTTPStatus.FORBIDDEN, response.text
    assert response.json()["type"] == "book-forbidden"
    assert instance.books_dir.joinpath(EPD_SHA).exists()
    assert (await other.get(f"/api/v1/books/{EPD_SHA}")).json()["state"] == "live"


@pytest.mark.parametrize("role", ["approver", "admin"])
async def test_approvers_and_admins_delete_anyones_book(instance: Instance, role: str) -> None:
    await instance.create_first_admin()
    adder = await instance.join("bea")
    deleter = await instance.join("dee", role=role)
    await upload(adder, EPD)

    response = await _delete(deleter)

    assert response.status_code == HTTPStatus.OK, response.text
    assert (response.json()["state"], response.json()["deleted_by"]) == ("deleted", "dee")


async def test_deleting_a_book_that_is_not_there_is_not_found(instance: Instance) -> None:
    await instance.create_first_admin()

    response = await _delete(instance.client, "0" * 64)

    assert response.status_code == HTTPStatus.NOT_FOUND, response.text
    assert response.json()["type"] == "book-not-found"


async def _book_test(instance: Instance, stub_engine: StubEngineRepo, title: str = "") -> int:
    """The stub engine registered, the EPD Book added, and a Fixed-games test that opens
    from it; returns the test's ID."""
    await instance.register_stub_engine(stub_engine)
    await upload(instance.client, EPD, name="Three moves")
    response = await instance.client.post(
        "/api/v1/tests",
        json=draft(
            {"dev_ref": "patch", "base_ref": "main", "games": 200, "book": EPD_SHA, "title": title}
        ),
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()["id"]


async def _act(instance: Instance, test_id: int, action: str) -> None:
    response = await instance.client.post(f"/api/v1/tests/{test_id}/{action}")
    assert response.status_code == HTTPStatus.OK, response.text


async def _test_state(instance: Instance, test_id: int) -> str:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()["state"]


@pytest.mark.parametrize("state", ["pending", "running", "paused"])
async def test_a_book_a_live_test_opens_from_may_not_be_deleted(
    instance: Instance, stub_engine: StubEngineRepo, state: str
) -> None:
    test_id = await _book_test(instance, stub_engine, title="Wider aspiration")
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=4) as worker:
        if state != "pending":
            assert await worker.request_batch() is not None
        if state == "paused":
            await _act(instance, test_id, "pause")
        assert await _test_state(instance, test_id) == state

        response = await _delete(instance.client)

    assert response.status_code == HTTPStatus.CONFLICT, response.text
    problem = response.json()
    assert problem["type"] == "book-in-use"
    assert problem["detail"] == f"Three moves is used by test {test_id}. Stop it first."
    assert instance.books_dir.joinpath(EPD_SHA).exists()
    book = (await instance.client.get(f"/api/v1/books/{EPD_SHA}")).json()
    assert book["state"] == "live"
    assert book["in_use_by"] == [{"id": test_id, "title": "Wider aspiration", "state": state}]
    log = (await instance.client.get("/api/v1/audit")).json()["items"]
    assert "book.deleted" not in [entry["action"] for entry in log]


@pytest.mark.parametrize("action", ["finish", "cancel"])
async def test_a_book_only_ended_tests_opened_from_may_be_deleted_and_they_keep_it(
    instance: Instance, stub_engine: StubEngineRepo, action: str
) -> None:
    test_id = await _book_test(instance, stub_engine)
    await _act(instance, test_id, action)

    response = await _delete(instance.client)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()["in_use_by"] == []
    # The test still shows the Book it opened from.
    shown = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert shown["book"]["sha256"] == EPD_SHA


async def _set_instance_book(client: httpx2.AsyncClient, test_type: str, book: str | None) -> None:
    path = f"/api/v1/instance/defaults/{test_type}"
    shipped = (await client.get(path)).json()
    response = await client.put(path, json={**shipped, "book": book})
    assert response.status_code == HTTPStatus.OK, response.text


INSTANCE_DEFAULT = {"kind": "instance", "type": "fixed_games", "engine": None, "preset": None}
ENGINE_DEFAULT = {"kind": "engine", "type": "sprt", "engine": "stub", "preset": None}
PRESET_DEFAULT = {"kind": "preset", "type": None, "engine": "stub", "preset": "Openings"}


@pytest.mark.parametrize(
    ("default", "where"),
    [
        (INSTANCE_DEFAULT, "the instance's Fixed-games defaults"),
        (ENGINE_DEFAULT, "stub's SPRT defaults"),
        (PRESET_DEFAULT, "stub's Preset Openings"),
    ],
    ids=["instance", "engine", "preset"],
)
async def test_a_book_any_default_names_may_not_be_deleted(
    instance: Instance, stub_engine: StubEngineRepo, default: dict, where: str
) -> None:
    await instance.register_stub_engine(stub_engine)
    client = instance.client
    await upload(client, EPD, name="Three moves")
    match default["kind"]:
        case "instance":
            await _set_instance_book(client, "fixed_games", EPD_SHA)
        case "engine":
            saved = await client.put("/api/v1/engines/stub/defaults/sprt", json={"book": EPD_SHA})
            assert saved.status_code == HTTPStatus.OK, saved.text
        case _:
            saved = await client.post(
                "/api/v1/engines/stub/presets",
                json={"name": "Openings", "settings": {"book": EPD_SHA}},
            )
            assert saved.status_code == HTTPStatus.CREATED, saved.text

    response = await _delete(client)

    assert response.status_code == HTTPStatus.CONFLICT, response.text
    assert response.json()["type"] == "book-in-use"
    assert response.json()["detail"] == (
        f"Three moves is the Book in {where}. Choose another Book there first."
    )
    book = (await client.get(f"/api/v1/books/{EPD_SHA}")).json()
    assert (book["state"], book["defaults"]) == ("live", [default])
    assert instance.books_dir.joinpath(EPD_SHA).exists()


async def test_a_book_used_by_tests_and_defaults_lists_them_all(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    first = await _book_test(instance, stub_engine)
    second = (
        await instance.client.post(
            "/api/v1/tests",
            json=draft({"dev_ref": "patch", "base_ref": "main", "games": 20, "book": EPD_SHA}),
        )
    ).json()["id"]
    await _set_instance_book(instance.client, "fixed_games", EPD_SHA)
    await instance.client.put("/api/v1/engines/stub/defaults/sprt", json={"book": EPD_SHA})

    response = await _delete(instance.client)

    assert response.json()["detail"] == (
        f"Three moves is used by tests {first} and {second} and is the Book in the instance's "
        "Fixed-games defaults and stub's SPRT defaults. "
        "Stop them and choose another Book there first."
    )
    book = (await instance.client.get(f"/api/v1/books/{EPD_SHA}")).json()
    assert [test["id"] for test in book["in_use_by"]] == [first, second]
    assert book["defaults"] == [INSTANCE_DEFAULT, ENGINE_DEFAULT]


async def test_a_book_no_longer_a_default_may_be_deleted(instance: Instance) -> None:
    await instance.create_first_admin()
    await upload(instance.client, EPD, name="Three moves")
    await _set_instance_book(instance.client, "sprt", EPD_SHA)
    await _set_instance_book(instance.client, "sprt", None)

    response = await _delete(instance.client)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()["defaults"] == []


DELETED_TO_LIVE = {"from": "deleted", "to": "live"}


async def test_adding_a_deleted_books_plain_text_again_restores_the_same_book(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await _book_test(instance, stub_engine)
    await _act(instance, test_id, "finish")
    added = (await instance.client.get(f"/api/v1/books/{EPD_SHA}")).json()
    assert (await _delete(instance.client)).status_code == HTTPStatus.OK
    member = await instance.join("bea")

    # However it is compressed or named, the same plain text is the same Book.
    again = await upload(member, gzip.compress(EPD), filename="again.epd.gz", name="Renamed")

    assert again.status_code == HTTPStatus.OK, again.text
    assert again.json() == added
    assert instance.books_dir.joinpath(EPD_SHA).read_bytes() == EPD
    listed = (await member.get("/api/v1/books")).json()
    assert (listed["total"], listed["items"]) == (1, [added])
    # Tests may choose it again.
    preview = await instance.client.post(
        "/api/v1/tests/preview",
        json=draft({"dev_ref": "patch", "base_ref": "main", "games": 20, "book": EPD_SHA}),
    )
    assert preview.status_code == HTTPStatus.OK, preview.text
    log = (await instance.client.get("/api/v1/audit")).json()["items"]
    entries = [
        (entry["action"], entry["actor"], entry["details"])
        for entry in log
        if entry["subject_type"] == "book"
    ]
    assert entries == [
        ("book.restored", "bea", {"state": DELETED_TO_LIVE, "source": "again.epd.gz"}),
        ("book.deleted", "ada", {"state": {"from": "live", "to": "deleted"}}),
        ("book.created", "ada", ANY),
    ]
    # The finished test still shows the Book it opened from.
    shown = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert shown["book"]["sha256"] == EPD_SHA


async def test_a_deleted_book_keeps_its_name_for_when_it_is_restored(instance: Instance) -> None:
    await instance.create_first_admin()
    await upload(instance.client, EPD, name="Three moves")
    await _delete(instance.client)

    other = await upload(instance.client, PGN, filename="b.pgn", name="three MOVES")

    assert other.status_code == HTTPStatus.CONFLICT, other.text
    assert other.json()["type"] == "book-name-taken"


async def test_deleting_a_deleted_book_changes_nothing(instance: Instance) -> None:
    await instance.create_first_admin()
    await upload(instance.client, EPD, name="Three moves")
    first = (await _delete(instance.client)).json()
    instance.clock.advance(timedelta(hours=1))

    again = await _delete(instance.client)

    assert again.status_code == HTTPStatus.OK, again.text
    assert again.json() == first
    log = (await instance.client.get("/api/v1/audit")).json()["items"]
    assert [entry["action"] for entry in log].count("book.deleted") == 1


@asynccontextmanager
async def _holding(url: str, lock: str) -> AsyncGenerator[None]:
    """A transaction elsewhere that holds the row lock `lock` takes for the block, which
    pauses a request that needs that row at that point."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection, connection.begin():
            await connection.execute(text(lock))
            yield
    finally:
        await engine.dispose()


async def _until(url: str, done: Callable[[], bool], waiting: int) -> None:
    """Until `done` holds or `waiting` connections wait on a lock, for up to 10 seconds."""
    engine = create_async_engine(url, poolclass=NullPool)
    query = text(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    try:
        with anyio.fail_after(10):
            while not done():
                async with engine.connect() as connection:
                    if (await connection.scalar(query) or 0) >= waiting:
                        return
                await anyio.sleep(0.02)
    finally:
        await engine.dispose()


async def _race(
    url: str,
    lock: str,
    paused: Callable[[], Awaitable[httpx2.Response]],
    meanwhile: Callable[[], Awaitable[httpx2.Response]],
) -> tuple[httpx2.Response, httpx2.Response]:
    """Start `paused`, a request that `lock`, held elsewhere, pauses partway; then start
    `meanwhile`, and let both finish once it has finished or waits too."""
    responses: dict[str, httpx2.Response] = {}

    async def run(name: str, request: Callable[[], Awaitable[httpx2.Response]]) -> None:
        responses[name] = await request()

    async with anyio.create_task_group() as tasks, _holding(url, lock):
        tasks.start_soon(run, "paused", paused)
        await _until(url, lambda: "paused" in responses, waiting=1)
        tasks.start_soon(run, "meanwhile", meanwhile)
        await _until(url, lambda: "meanwhile" in responses, waiting=2)
    return responses["paused"], responses["meanwhile"]


async def _default_isolation(url: str, level: str) -> None:
    """Make `level` the database's default isolation, for the connections opened after."""
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            name = await connection.scalar(text("SELECT current_database()"))
            await connection.execute(
                text(f"ALTER DATABASE \"{name}\" SET default_transaction_isolation = '{level}'")
            )
    finally:
        await engine.dispose()


# The instance keeps to read committed, whatever the database's default.
@pytest.mark.parametrize("database_default", ["read committed", "repeatable read"])
async def test_a_book_chosen_by_a_test_being_created_is_not_deleted_under_it(
    start_instance: StartInstance,
    own_database: str,
    stub_engine: StubEngineRepo,
    database_default: str,
) -> None:
    await _default_isolation(own_database, database_default)
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.register_stub_engine(stub_engine)
        await upload(instance.client, EPD, name="Three moves")
        new_test = draft({"dev_ref": "patch", "base_ref": "main", "games": 20, "book": EPD_SHA})

        # The test's row names its Engine, so creating it waits there, after the Book
        # was checked.
        created, deleted = await _race(
            own_database,
            "SELECT 1 FROM engines FOR UPDATE",
            lambda: instance.client.post("/api/v1/tests", json=new_test),
            lambda: _delete(instance.client),
        )

        assert created.status_code == HTTPStatus.CREATED, created.text
        assert deleted.status_code == HTTPStatus.CONFLICT, deleted.text
        book = (await instance.client.get(f"/api/v1/books/{EPD_SHA}")).json()
        users = [test["id"] for test in book["in_use_by"]]
        assert (book["state"], users) == ("live", [created.json()["id"]])
        assert instance.books_dir.joinpath(EPD_SHA).exists()


async def test_a_book_being_made_a_default_is_not_deleted_under_it(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        await upload(instance.client, EPD, name="Three moves")
        path = "/api/v1/instance/defaults/fixed_games"
        defaults = {**(await instance.client.get(path)).json(), "book": EPD_SHA}

        # Saving the defaults waits for their row, after the Book was checked.
        chosen, deleted = await _race(
            own_database,
            "SELECT 1 FROM instance_defaults FOR UPDATE",
            lambda: instance.client.put(path, json=defaults),
            lambda: _delete(instance.client),
        )

        assert chosen.status_code == HTTPStatus.OK, chosen.text
        assert deleted.status_code == HTTPStatus.CONFLICT, deleted.text
        book = (await instance.client.get(f"/api/v1/books/{EPD_SHA}")).json()
        assert (book["state"], book["defaults"]) == ("live", [INSTANCE_DEFAULT])


async def test_a_test_created_while_its_book_is_deleted_is_refused(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.register_stub_engine(stub_engine)
        await upload(instance.client, EPD, name="Three moves")
        new_test = draft({"dev_ref": "patch", "base_ref": "main", "games": 20, "book": EPD_SHA})

        # Recording who deleted the Book waits for their row, after the deletion took
        # the Book. It holds the Book until it commits, so the test, checking it
        # meanwhile, finds it deleted.
        deleted, created = await _race(
            own_database,
            "SELECT 1 FROM users FOR UPDATE",
            lambda: _delete(instance.client),
            lambda: instance.client.post("/api/v1/tests", json=new_test),
        )

        assert deleted.status_code == HTTPStatus.OK, deleted.text
        assert created.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, created.text
        assert [e["type"] for e in created.json()["errors"]] == ["book_deleted"]


async def test_a_deleted_books_file_left_behind_is_never_served_and_goes_on_a_second_delete(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await upload(instance.client, EPD, name="Three moves")
    assert (await _delete(instance.client)).status_code == HTTPStatus.OK
    # The file stayed on disk, as when removing it failed after the deletion was kept.
    instance.books_dir.joinpath(EPD_SHA).write_bytes(EPD)
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=4) as worker:
        served = await worker.client.get(f"/worker/files/{EPD_SHA}")
    again = await _delete(instance.client)

    assert served.status_code == HTTPStatus.NOT_FOUND, served.text
    assert served.json()["type"] == "file-not-found"
    assert again.status_code == HTTPStatus.OK, again.text
    assert not instance.books_dir.joinpath(EPD_SHA).exists()
