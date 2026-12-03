"""Choosing a Book for a test: the instance's default, an Engine's or a Preset's, or the
author's Override, resolved by the same rules for the preview and creation, and
snapshotted with what its Batches need to play it."""

import hashlib
from http import HTTPStatus
from typing import TYPE_CHECKING

from sqlalchemy import text
from test_books import EPD, PGN, upload

if TYPE_CHECKING:
    from collections.abc import Mapping

    import httpx2
    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance

EPD_SHA = hashlib.sha256(EPD).hexdigest()
PGN_SHA = hashlib.sha256(PGN).hexdigest()
DRAFT = {
    "type": "fixed_games",
    "dev": {"engine": "stub", "ref": "patch"},
    "base": {"engine": "stub", "ref": "main"},
}
EPD_SNAPSHOT = {
    "sha256": EPD_SHA,
    "name": "Three moves",
    "format": "epd",
    "variant": "standard",
    "plies": None,
}
PGN_SNAPSHOT = {
    "sha256": PGN_SHA,
    "name": "Sicilians",
    "format": "pgn",
    "variant": "frc",
    "plies": 8,
}


async def _books(instance: Instance) -> None:
    """An EPD Book and an FRC PGN Book that plays 8 plies of each game."""
    for response in (
        await upload(instance.client, EPD, name="Three moves"),
        await upload(
            instance.client, PGN, name="Sicilians", filename="b.pgn", variant="frc", plies=8
        ),
    ):
        assert response.status_code == HTTPStatus.CREATED, response.text


async def _set_instance_book(client: httpx2.AsyncClient, book: str | None) -> httpx2.Response:
    shipped = (await client.get("/api/v1/instance/defaults/fixed_games")).json()
    return await client.put("/api/v1/instance/defaults/fixed_games", json={**shipped, "book": book})


async def _create(instance: Instance, draft: Mapping[str, object]) -> dict:
    response = await instance.client.post("/api/v1/tests", json=draft)
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()


async def test_a_test_plays_the_instance_default_book_and_keeps_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _books(instance)
    saved = await _set_instance_book(instance.client, EPD_SHA)

    preview = await instance.client.post("/api/v1/tests/preview", json=DRAFT)
    test = await _create(instance, DRAFT)

    assert saved.status_code == HTTPStatus.OK, saved.text
    assert preview.status_code == HTTPStatus.OK, preview.text
    assert preview.json()["settings"]["book"] == EPD_SHA
    assert preview.json()["sources"]["book"] == "instance"
    assert test["book"] == EPD_SNAPSHOT
    assert test["sources"]["book"] == "instance"
    # A later default leaves the test's Book as it was.
    await _set_instance_book(instance.client, PGN_SHA)
    shown = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert shown["book"] == EPD_SNAPSHOT


async def test_a_member_overrides_the_default_book_with_a_pgn_book(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _books(instance)
    await _set_instance_book(instance.client, EPD_SHA)
    member = await instance.join("bea")
    draft = {**DRAFT, "overrides": {"book": PGN_SHA}}

    preview = await member.post("/api/v1/tests/preview", json=draft)
    created = await member.post("/api/v1/tests", json=draft)

    assert preview.status_code == HTTPStatus.OK, preview.text
    assert preview.json()["settings"]["book"] == PGN_SHA
    assert preview.json()["stack"]["book"] == [
        {"source": "instance", "label": "Instance", "value": EPD_SHA, "applied": True},
        {"source": "override", "label": "Override", "value": PGN_SHA, "applied": True},
    ]
    assert created.status_code == HTTPStatus.CREATED, created.text
    test = created.json()
    assert test["book"] == PGN_SNAPSHOT
    assert (test["sources"]["book"], test["overrides"]) == ("override", {"book": PGN_SHA})


async def test_an_override_of_no_book_plays_from_the_start_position(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _books(instance)
    await _set_instance_book(instance.client, EPD_SHA)

    test = await _create(instance, {**DRAFT, "overrides": {"book": None}})

    assert (test["book"], test["sources"]["book"]) == (None, "override")


def _lose_file(instance: Instance, sha256: str) -> None:
    """The Book's file goes missing from the instance's disk, while its row stays."""
    instance.books_dir.joinpath(sha256).unlink()


async def _delete(instance: Instance, connection: AsyncConnection, sha256: str) -> None:
    """Delete the Book as the first admin: its file goes and its row records who and when.
    Done directly until Books have a delete action."""
    _lose_file(instance, sha256)
    await connection.execute(
        text(
            "UPDATE books SET deleted_at = now(), "
            "deleted_by_id = (SELECT id FROM users WHERE username = 'ada') "
            "WHERE sha256 = :sha256"
        ),
        {"sha256": sha256},
    )


UNKNOWN_SHA = "0" * 64


async def test_only_a_live_book_may_be_a_default(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _books(instance)
    await _delete(instance, connection, PGN_SHA)
    client = instance.client

    unknown = await _set_instance_book(client, UNKNOWN_SHA)
    deleted = await _set_instance_book(client, PGN_SHA)
    engine = await client.put("/api/v1/engines/stub/defaults/sprt", json={"book": PGN_SHA})
    preset = await client.post(
        "/api/v1/engines/stub/presets", json={"name": "Openings", "settings": {"book": PGN_SHA}}
    )
    live = await client.put("/api/v1/engines/stub/defaults/sprt", json={"book": EPD_SHA})

    for refused, loc in (
        (unknown, ["body", "book"]),
        (deleted, ["body", "book"]),
        (engine, ["body", "book"]),
        (preset, ["body", "settings", "book"]),
    ):
        assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
        assert [e["loc"] for e in refused.json()["errors"]] == [loc]
    assert deleted.json()["errors"][0]["type"] == "book_deleted"
    assert unknown.json()["errors"][0]["type"] == "book_not_found"
    assert live.status_code == HTTPStatus.OK, live.text
    # A Book whose file went missing is no default either, until it is added again.
    _lose_file(instance, EPD_SHA)
    missing = await _set_instance_book(client, EPD_SHA)
    assert [e["type"] for e in missing.json()["errors"]] == ["book_missing"]
    assert (await upload(client, EPD, name="Three moves")).status_code == HTTPStatus.OK
    assert (await _set_instance_book(client, EPD_SHA)).status_code == HTTPStatus.OK


async def test_a_draft_needs_a_live_book(instance: Instance, stub_engine: StubEngineRepo) -> None:
    await instance.register_stub_engine(stub_engine)
    await _books(instance)
    await _set_instance_book(instance.client, EPD_SHA)
    _lose_file(instance, EPD_SHA)

    default = await instance.client.post("/api/v1/tests/preview", json=DRAFT)
    overridden = await instance.client.post(
        "/api/v1/tests", json={**DRAFT, "overrides": {"book": UNKNOWN_SHA}}
    )
    replaced = await instance.client.post(
        "/api/v1/tests/preview", json={**DRAFT, "overrides": {"book": PGN_SHA}}
    )

    assert default.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, default.text
    assert default.json()["errors"] == [
        {
            "loc": ["settings", "book"],
            "msg": (
                "Instance: The Book Three moves has no file on the instance. "
                "Add it again to restore it, or choose another Book."
            ),
            "type": "book_missing",
        }
    ]
    assert overridden.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, overridden.text
    assert [e["type"] for e in overridden.json()["errors"]] == ["book_not_found"]
    # A live Override stands in for the missing default.
    assert replaced.status_code == HTTPStatus.OK, replaced.text


async def _clone_draft(instance: Instance, test_id: int) -> tuple[dict, dict]:
    """A test's clone, and the draft the New test form sends from it."""
    response = await instance.client.get(f"/api/v1/tests/{test_id}/clone")
    assert response.status_code == HTTPStatus.OK, response.text
    clone = response.json()
    draft = {key: clone[key] for key in ("type", "preset", "overrides")}
    draft["dev"] = {"engine": clone["dev"]["engine"], "ref": clone["dev"]["ref"]}
    draft["base"] = {"engine": clone["base"]["engine"], "ref": clone["base"]["ref"]}
    draft["clone_of"] = test_id
    return clone, draft


async def test_a_clone_carries_its_book_and_needs_a_live_one(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _books(instance)
    test = await _create(instance, {**DRAFT, "overrides": {"book": PGN_SHA}})
    await _delete(instance, connection, PGN_SHA)

    clone, draft = await _clone_draft(instance, test["id"])
    refused = await instance.client.post("/api/v1/tests/preview", json=draft)
    submitted = await instance.client.post("/api/v1/tests", json=draft)
    replaced = {**draft, "overrides": {**draft["overrides"], "book": EPD_SHA}}
    created = await instance.client.post("/api/v1/tests", json=replaced)

    assert clone["overrides"] == {"book": PGN_SHA}
    assert clone["original"]["book"] == PGN_SHA
    assert "book" not in clone["changed"]
    # The SPA shows the original's Book as deleted from the catalog.
    assert (await instance.client.get(f"/api/v1/books/{PGN_SHA}")).json()["state"] == "deleted"
    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
    assert [e["type"] for e in refused.json()["errors"]] == ["book_deleted"]
    assert submitted.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, submitted.text
    assert [e["type"] for e in submitted.json()["errors"]] == ["book_deleted"]
    assert created.status_code == HTTPStatus.CREATED, created.text
    assert created.json()["book"] == EPD_SNAPSHOT
    # The original keeps its snapshot.
    shown = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert shown["book"] == PGN_SNAPSHOT


async def test_a_clone_flags_a_default_book_that_changed(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _books(instance)
    await _set_instance_book(instance.client, EPD_SHA)
    test = await _create(instance, DRAFT)
    await _set_instance_book(instance.client, PGN_SHA)

    clone, draft = await _clone_draft(instance, test["id"])
    preview = await instance.client.post("/api/v1/tests/preview", json=draft)

    assert clone["overrides"] == {}
    assert clone["original"]["book"] == EPD_SHA
    assert "book" in clone["changed"]
    assert preview.json()["settings"]["book"] == PGN_SHA


async def test_tests_and_defaults_without_a_book_still_work(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    shipped = (await instance.client.get("/api/v1/instance/defaults/fixed_games")).json()

    test = await _create(instance, DRAFT)
    clone, draft = await _clone_draft(instance, test["id"])
    again = await _create(instance, draft)

    # The instance starts with no Book, as an upgraded instance does.
    assert shipped["book"] is None
    assert (test["book"], test["sources"]["book"]) == (None, "instance")
    assert clone["original"]["book"] is None
    assert clone["changed"] == []
    assert again["book"] is None


async def test_a_test_created_before_books_shows_and_clones_with_no_book(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _books(instance)
    test = await _create(instance, DRAFT)
    # As the upgrade leaves a test created before Books.
    await connection.execute(
        text("UPDATE tests SET setting_sources = setting_sources - 'book' WHERE id = :id"),
        {"id": test["id"]},
    )
    await _set_instance_book(instance.client, EPD_SHA)

    shown = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    clone, draft = await _clone_draft(instance, test["id"])
    again = await _create(instance, draft)

    assert (shown["book"], "book" in shown["sources"]) == (None, False)
    # It played from the start position; its clone takes today's default.
    assert clone["original"]["book"] is None
    assert "book" in clone["changed"]
    assert again["book"] == EPD_SNAPSHOT
