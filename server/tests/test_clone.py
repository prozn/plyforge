"""Cloning a test: its Revisions, Overrides and Preset carried into a draft that
resolves against the defaults as they are now, with every setting that resolves
otherwise than the original flagged."""

from http import HTTPStatus
from typing import TYPE_CHECKING

from stub_engine import StubEngineRepo

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    import httpx2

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
    await _put(instance.client, "/api/v1/instance/defaults/sprt", {**shipped, "alpha": 0.1})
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
    assert body["changed"] == ["tc", "elo1"]
    # The draft previews as the clone resolved it.
    preview = await bob.post(
        "/api/v1/tests/preview",
        json={k: body[k] for k in ("type", "dev", "base", "preset", "overrides")},
    )
    assert preview.status_code == HTTPStatus.OK, preview.text
    assert (preview.json()["settings"]["tc"], preview.json()["settings"]["elo1"]) == (
        "120+1.2",
        NEW_ELO1,
    )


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


async def test_saved_defaults_flow_into_the_next_preview_for_their_writers_only(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    bob = await instance.join("bob")
    carol = await instance.join("carol")
    await instance.client.post("/api/v1/engines/stub/owners", json={"username": "bob"})
    draft = {k: DRAFT[k] for k in ("type", "dev", "base")}

    refused = [
        await carol.put("/api/v1/engines/stub/defaults/sprt", json={"tc": "1+0.01"}),
        await carol.post("/api/v1/engines/stub/presets", json={"name": "X", "settings": {}}),
        await carol.patch("/api/v1/engines/stub/presets/LTC", json={"settings": {}}),
        await carol.delete("/api/v1/engines/stub/presets/LTC"),
        await bob.put("/api/v1/instance/defaults/sprt", json={}),
    ]
    await _put(bob, "/api/v1/engines/stub/defaults/sprt", {"elo1": STUB_ELO1, "tc": "1+0.01"})
    saved = (await carol.post("/api/v1/tests/preview", json=draft)).json()
    # Clearing a value passes the instance's through again.
    await _put(bob, "/api/v1/engines/stub/defaults/sprt", {"elo1": STUB_ELO1})
    cleared = (await carol.post("/api/v1/tests/preview", json=draft)).json()

    assert [r.status_code for r in refused] == [HTTPStatus.FORBIDDEN] * len(refused)
    assert (saved["settings"]["tc"], saved["sources"]["tc"]) == ("1+0.01", "engine")
    assert (cleared["settings"]["tc"], cleared["sources"]["tc"]) == ("10+0.1", "instance")
