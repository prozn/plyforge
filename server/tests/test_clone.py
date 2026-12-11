"""Cloning a test: its Revisions, Overrides and Preset carried into a draft that
resolves against the defaults as they are now, with every setting that resolves
otherwise than the original flagged."""

from http import HTTPStatus
from typing import TYPE_CHECKING

from sqlalchemy import text
from stub_engine import StubEngineRepo

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    import httpx2
    from sqlalchemy.ext.asyncio import AsyncConnection

    from conftest import Instance

OTHER_BENCH = 4444444
TYPED_DEV_BENCH = 1234
TYPED_BASE_BENCH = 5678
STUB_ELO1 = 3
NEW_ELO1 = 5
OVERRIDES = {"elo0": 0, "alpha": 0.05, "base": {"threads": 1}}


async def _put(client: httpx2.AsyncClient, path: str, body: object) -> None:
    response = await client.put(path, json=body)
    assert response.status_code == HTTPStatus.OK, response.text


async def _create(instance: Instance, draft: Mapping[str, object]) -> dict:
    response = await instance.client.post("/api/v1/tests", json=draft)
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()


async def _two_engines(instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path) -> None:
    """The stub engine, with SPRT defaults and an LTC Preset, and Other, a second Engine
    whose `main` has its own bench."""
    await instance.register_stub_engine(stub_engine)
    other = StubEngineRepo.create(tmp_path / "hosts" / "other.git", bench=OTHER_BENCH)
    await instance.register_engine(other.url, name="Other")
    await _put(instance.client, "/api/v1/engines/stub/defaults/sprt", {"elo1": STUB_ELO1})
    preset = await instance.client.post(
        "/api/v1/engines/stub/presets", json={"name": "LTC", "settings": {"tc": "60+0.6"}}
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text


DEV = {"engine": "stub", "ref": "patch"}
BASE = {"engine": "other", "ref": "main"}
DRAFT = {
    "type": "sprt",
    "dev": DEV,
    "base": BASE,
    "preset": "LTC",
    "overrides": OVERRIDES,
    "title": "Faster movegen",
    "description": "Unrolls the loop.",
}
DRAFT_FIELDS = ("type", "dev", "base", "preset", "overrides")


async def test_a_clone_carries_the_draft_and_flags_what_resolves_otherwise_now(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    test = await _create(instance, DRAFT)
    # The defaults change after creation: the Engine's Elo1 and the Preset's time
    # control. The instance's alpha changes too, but the test overrode it with the
    # value it had, so the Override keeps it.
    await _put(instance.client, "/api/v1/engines/stub/defaults/sprt", {"elo1": NEW_ELO1})
    await instance.client.patch(
        "/api/v1/engines/stub/presets/LTC", json={"settings": {"tc": "120+1.2"}}
    )
    shipped = (await instance.client.get("/api/v1/instance/defaults/sprt")).json()
    await _put(
        instance.client, "/api/v1/instance/defaults/sprt", {**shipped, "alpha": 0.1, "hash": 32}
    )
    bob = await instance.join("bob")

    clone = await bob.get(f"/api/v1/tests/{test['id']}/clone")

    assert clone.status_code == HTTPStatus.OK, clone.text
    body = clone.json()
    assert body["type"] == "sprt"
    assert body["dev"] == {"engine": "stub", "ref": "patch", "bench": None}
    assert body["base"] == {"engine": "other", "ref": "main", "bench": None}
    assert body["preset"] == "LTC"
    assert body["overrides"] == OVERRIDES
    assert (body["title"], body["description"]) == ("Faster movegen", "Unrolls the loop.")
    assert body["original"]["tc"] == "60+0.6"
    assert body["original"]["elo1"] == STUB_ELO1
    assert body["original"]["base.threads"] == 1
    assert (body["original"]["dev.hash"], body["original"]["base.hash"]) == (16, 16)
    assert body["changed"] == ["tc", "elo1", "dev.hash", "base.hash"]
    # The draft previews as the clone resolved it.
    preview = await bob.post(
        "/api/v1/tests/preview",
        json={**{key: body[key] for key in DRAFT_FIELDS}, "clone_of": test["id"]},
    )
    assert preview.status_code == HTTPStatus.OK, preview.text
    assert (preview.json()["settings"]["tc"], preview.json()["settings"]["elo1"]) == (
        "120+1.2",
        NEW_ELO1,
    )


async def test_a_clone_takes_instance_scheduling_and_compares_with_creation(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    await _put(
        instance.client,
        "/api/v1/engines/stub/defaults/sprt",
        {"priority": 5, "throughput": 150},
    )
    preset = await instance.client.patch(
        "/api/v1/engines/stub/presets/LTC",
        json={"settings": {"tc": "60+0.6", "priority": 10, "throughput": 200}},
    )
    assert preset.status_code == HTTPStatus.OK, preset.text
    test = await _create(
        instance, {**DRAFT, "overrides": {**OVERRIDES, "priority": 20, "throughput": 250}}
    )
    path = f"/api/v1/tests/{test['id']}"
    edited = await instance.client.patch(path, json={"priority": 30, "throughput": 300})
    assert edited.status_code == HTTPStatus.OK, edited.text
    defaults = (await instance.client.get("/api/v1/instance/defaults/sprt")).json()
    await _put(
        instance.client,
        "/api/v1/instance/defaults/sprt",
        {**defaults, "priority": 20, "throughput": 300},
    )
    bob = await instance.join("bob")

    clone = await bob.get(f"{path}/clone")
    assert clone.status_code == HTTPStatus.OK, clone.text
    body = clone.json()
    assert body["overrides"] == OVERRIDES
    assert (body["original"]["priority"], body["original"]["throughput"]) == (20, 250)
    # Live edits would give both the wrong flag for priority and miss the throughput change.
    assert body["changed"] == ["throughput"]
    regular = {key: body[key] for key in DRAFT_FIELDS}
    ordinary = await bob.post("/api/v1/tests/preview", json=regular)
    assert ordinary.status_code == HTTPStatus.OK, ordinary.text
    assert (ordinary.json()["settings"]["priority"], ordinary.json()["settings"]["throughput"]) == (
        10,
        200,
    )
    assert ordinary.json()["sources"]["throughput"] == "preset"
    for endpoint in ("/api/v1/tests/preview", "/api/v1/tests"):
        missing = await bob.post(endpoint, json={**regular, "clone_of": test["id"] + 1000})
        assert missing.status_code == HTTPStatus.NOT_FOUND, missing.text
    draft = {**regular, "clone_of": test["id"]}

    preview = await bob.post("/api/v1/tests/preview", json=draft)
    assert preview.status_code == HTTPStatus.OK, preview.text
    effective = preview.json()
    assert (effective["settings"]["priority"], effective["settings"]["throughput"]) == (20, 300)
    for setting in ("priority", "throughput"):
        assert effective["sources"][setting] == "instance"
        assert [entry["source"] for entry in effective["stack"][setting]] == ["instance"]

    created = await bob.post("/api/v1/tests", json=draft)
    assert created.status_code == HTTPStatus.CREATED, created.text
    assert (created.json()["priority"], created.json()["throughput"]) == (20, 300)
    assert created.json()["overrides"] == OVERRIDES

    custom = {**draft, "overrides": {**OVERRIDES, "priority": 40, "throughput": 400}}
    forbidden = await bob.post("/api/v1/tests/preview", json=custom)
    assert forbidden.status_code == HTTPStatus.FORBIDDEN, forbidden.text
    allowed = await _create(instance, custom)
    assert (allowed["priority"], allowed["throughput"]) == (40, 400)
    assert (allowed["sources"]["priority"], allowed["sources"]["throughput"]) == (
        "override",
        "override",
    )


async def test_a_clone_compares_an_edited_setting_with_creation_without_its_history(
    instance: Instance,
    stub_engine: StubEngineRepo,
    tmp_path: Path,
    connection: AsyncConnection,
) -> None:
    """A test keeps its settings as created, so its History isn't needed to compare."""
    await _two_engines(instance, stub_engine, tmp_path)
    test = await _create(instance, DRAFT)
    created = test["throughput"]
    path = f"/api/v1/tests/{test['id']}"
    edited = await instance.client.patch(path, json={"throughput": created + 200})
    assert edited.status_code == HTTPStatus.OK, edited.text
    await connection.execute(
        text(
            "DELETE FROM audit_entries WHERE subject_type = 'test' "
            "AND subject_id = :test_id AND action = 'test.created'"
        ),
        {"test_id": str(test["id"])},
    )

    clone = await instance.client.get(f"{path}/clone")
    assert clone.status_code == HTTPStatus.OK, clone.text
    assert clone.json()["original"]["throughput"] == created
    assert "throughput" not in clone.json()["changed"]


async def test_a_clone_keeps_a_typed_bench_only_for_the_same_commit(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    test = await _create(
        instance,
        {
            **DRAFT,
            "dev": {**DEV, "bench": TYPED_DEV_BENCH},
            "base": {**BASE, "bench": TYPED_BASE_BENCH},
        },
    )
    # Dev's branch moves on; Base's stays where it was.
    stub_engine.commit(bench=999, message="Moved on", branch="patch")

    clone = await instance.client.get(f"/api/v1/tests/{test['id']}/clone")

    assert clone.status_code == HTTPStatus.OK, clone.text
    assert clone.json()["dev"] == {"engine": "stub", "ref": "patch", "bench": None}
    assert clone.json()["base"] == {"engine": "other", "ref": "main", "bench": TYPED_BASE_BENCH}


async def test_a_clone_inherits_the_base_revision_its_original_inherited(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    test = await _create(instance, {**DRAFT, "base": {"engine": "other"}})
    await instance.client.patch("/api/v1/engines/other", json={"default_base_ref": "stable"})

    clone = await instance.client.get(f"/api/v1/tests/{test['id']}/clone")

    assert clone.json()["base"] == {"engine": "other", "ref": None, "bench": None}
    assert clone.json()["original"]["base.ref"] == "main"
    assert "base.ref" in clone.json()["changed"]


async def test_a_clone_flags_a_setting_its_deleted_preset_gave(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    test = await _create(instance, DRAFT)
    await instance.client.delete("/api/v1/engines/stub/presets/LTC")

    clone = await instance.client.get(f"/api/v1/tests/{test['id']}/clone")

    # The draft still names it, for the form to say it's gone.
    assert clone.status_code == HTTPStatus.OK, clone.text
    assert clone.json()["preset"] == "LTC"
    assert clone.json()["changed"] == ["tc"]


async def test_a_clone_flags_a_reference_nps_that_changed_since(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    test = await _create(instance, DRAFT)
    before = test["reference_nps"]
    await instance.client.patch("/api/v1/engines/stub", json={"reference_nps": before * 2})

    clone = await instance.client.get(f"/api/v1/tests/{test['id']}/clone")
    body = clone.json()
    preview = await instance.client.post(
        "/api/v1/tests/preview",
        json={**{key: body[key] for key in DRAFT_FIELDS}, "clone_of": test["id"]},
    )

    assert body["original"]["reference_nps"] == before
    assert "reference_nps" in body["changed"]
    assert preview.json()["settings"]["reference_nps"] == before * 2
