"""Choosing each side's Network for a test: its Engine's default, a Preset's where the
side's Engine has that Network, or the author's Override for that side, resolved by the
same rules for the preview, creation and a clone, and snapshotted by hash."""

import hashlib
from http import HTTPStatus
from typing import TYPE_CHECKING

from sqlalchemy import text
from test_networks import default_network_path, delete_network, upload

if TYPE_CHECKING:
    from collections.abc import Mapping

    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance

MAIN = b"main weights"
NEXT = b"next weights"
OTHER = b"other weights"
MAIN_SHA = hashlib.sha256(MAIN).hexdigest()
NEXT_SHA = hashlib.sha256(NEXT).hexdigest()
OTHER_SHA = hashlib.sha256(OTHER).hexdigest()
DRAFT = {
    "type": "fixed_games",
    "dev": {"engine": "stub", "ref": "patch"},
    "base": {"engine": "stub", "ref": "main"},
}
# Dev plays the stub, Base plays Other, an Engine of the same repository.
CROSS_DRAFT = {**DRAFT, "base": {"engine": "other", "ref": "main"}}


async def _networks(instance: Instance, engine: str, *files: tuple[bytes, str]) -> None:
    for content, name in files:
        response = await upload(instance.client, content, engine=engine, name=name)
        assert response.status_code == HTTPStatus.CREATED, response.text


async def _make_default(instance: Instance, engine: str, sha256: str | None) -> None:
    response = await instance.client.put(default_network_path(engine), json={"sha256": sha256})
    assert response.status_code == HTTPStatus.OK, response.text


async def _create(instance: Instance, draft: Mapping[str, object]) -> dict:
    response = await instance.client.post("/api/v1/tests", json=draft)
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()


async def test_each_side_plays_its_engines_default_network_and_keeps_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _networks(instance, "stub", (MAIN, "Main"), (NEXT, "Next"))
    await _make_default(instance, "stub", MAIN_SHA)

    preview = await instance.client.post("/api/v1/tests/preview", json=DRAFT)
    test = await _create(instance, DRAFT)

    assert preview.status_code == HTTPStatus.OK, preview.text
    settings = preview.json()["settings"]
    assert (settings["dev"]["network"], settings["base"]["network"]) == (MAIN_SHA, MAIN_SHA)
    assert preview.json()["stack"]["dev.network"] == [
        {"source": "engine", "label": "Stub", "value": MAIN_SHA, "applied": True},
    ]
    main = {"sha256": MAIN_SHA, "name": "Main"}
    assert (test["dev_network"], test["base_network"]) == (main, main)
    assert test["sources"]["dev.network"] == "engine"
    # A later default leaves the test's Networks as they were.
    await _make_default(instance, "stub", NEXT_SHA)
    shown = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert (shown["dev_network"], shown["base_network"]) == (main, main)


async def _cross_engines(instance: Instance, stub_engine: StubEngineRepo) -> None:
    """The stub with Main (its default) and Next, and Other with Other (its default)."""
    await instance.register_stub_engine(stub_engine)
    await instance.register_engine(stub_engine.url, name="Other")
    await _networks(instance, "stub", (MAIN, "Main"), (NEXT, "Next"))
    await _networks(instance, "other", (OTHER, "Other net"))
    await _make_default(instance, "stub", MAIN_SHA)
    await _make_default(instance, "other", OTHER_SHA)


async def test_a_presets_network_applies_only_to_a_side_whose_engine_has_it(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await _cross_engines(instance, stub_engine)
    preset = await instance.client.post(
        "/api/v1/engines/stub/presets", json={"name": "Next net", "settings": {"network": NEXT_SHA}}
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text
    draft = {**CROSS_DRAFT, "preset": "Next net"}

    preview = await instance.client.post("/api/v1/tests/preview", json=draft)
    test = await _create(instance, draft)

    assert preview.status_code == HTTPStatus.OK, preview.text
    body = preview.json()
    assert (body["settings"]["dev"]["network"], body["sources"]["dev.network"]) == (
        NEXT_SHA,
        "preset",
    )
    # Other has no such Network, so Base falls through to Other's default, with a notice.
    assert (body["settings"]["base"]["network"], body["sources"]["base.network"]) == (
        OTHER_SHA,
        "engine",
    )
    assert body["stack"]["base.network"] == [
        {"source": "engine", "label": "Other", "value": OTHER_SHA, "applied": True},
        {"source": "preset", "label": "Next net", "value": NEXT_SHA, "applied": False},
    ]
    assert [(n["loc"], n["type"]) for n in body["notices"]] == [
        (["settings", "base", "network"], "preset_network_skipped")
    ]
    assert test["dev_network"] == {"sha256": NEXT_SHA, "name": "Next"}
    assert test["base_network"] == {"sha256": OTHER_SHA, "name": "Other net"}


async def test_a_side_whose_profile_sets_no_network_variable_plays_with_no_network(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Dev's profile builds an engine that bundles its own network, so Dev plays with
    none whatever the stack gives, here its Engine's default and an Override, and says
    so; Base keeps its Engine's default."""
    await _cross_engines(instance, stub_engine)
    bundled = await instance.client.post(
        "/api/v1/engines/stub/profiles", json={"name": "bundled", "network_make_variable": None}
    )
    assert bundled.status_code == HTTPStatus.CREATED, bundled.text
    draft = {**CROSS_DRAFT, "overrides": {"dev": {"profile": "bundled", "network": NEXT_SHA}}}

    preview = await instance.client.post("/api/v1/tests/preview", json=draft)
    test = await _create(instance, draft)

    assert preview.status_code == HTTPStatus.OK, preview.text
    body = preview.json()
    assert (body["settings"]["dev"]["network"], body["sources"]["dev.network"]) == (
        None,
        "override",
    )
    assert body["stack"]["dev.network"] == [
        {"source": "engine", "label": "Stub", "value": MAIN_SHA, "applied": False},
        {"source": "override", "label": "Override", "value": NEXT_SHA, "applied": False},
    ]
    assert [(n["loc"], n["type"]) for n in body["notices"]] == [
        (["settings", "dev", "network"], "network_unused")
    ]
    assert (test["dev_network"], test["base_network"]) == (
        None,
        {"sha256": OTHER_SHA, "name": "Other net"},
    )


async def test_a_member_overrides_each_sides_network_separately_or_with_none(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await _cross_engines(instance, stub_engine)
    member = await instance.join("bea")
    draft = {**CROSS_DRAFT, "overrides": {"dev": {"network": NEXT_SHA}, "base": {"network": None}}}

    created = await member.post("/api/v1/tests", json=draft)

    assert created.status_code == HTTPStatus.CREATED, created.text
    test = created.json()
    assert (test["dev_network"], test["base_network"]) == (
        {"sha256": NEXT_SHA, "name": "Next"},
        None,
    )
    assert (test["sources"]["dev.network"], test["sources"]["base.network"]) == (
        "override",
        "override",
    )


def _lose_file(instance: Instance, sha256: str) -> None:
    """The Network's file goes missing from the instance's disk, while its row stays."""
    instance.networks_dir.joinpath(sha256).unlink()


async def test_a_side_may_play_only_a_live_network_of_its_own_engine(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    """One case stands for each refusal, as the resolver checks a default and each
    side's Override the same way: missing, deleted and another Engine's, then none."""
    await _cross_engines(instance, stub_engine)
    await delete_network(connection, "Next")
    _lose_file(instance, MAIN_SHA)

    def overriding(dev: str, base: str) -> dict:
        return {**CROSS_DRAFT, "overrides": {"dev": {"network": dev}, "base": {"network": base}}}

    # Dev's default, Main, has lost its file; Base names the stub's Network, not Other's.
    defaults = await instance.client.post("/api/v1/tests/preview", json=CROSS_DRAFT)
    crossed = await instance.client.post("/api/v1/tests", json=overriding(NEXT_SHA, MAIN_SHA))

    assert defaults.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, defaults.text
    assert defaults.json()["errors"] == [
        {
            "loc": ["settings", "dev", "network"],
            "msg": (
                "Stub: The Network Main has no file on the instance. "
                "Upload it again to restore it, or choose another Network."
            ),
            "type": "network_missing",
        }
    ]
    assert crossed.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, crossed.text
    assert [(e["loc"], e["type"]) for e in crossed.json()["errors"]] == [
        (["settings", "dev", "network"], "network_deleted"),
        (["settings", "base", "network"], "network_not_found"),
    ]
    # No Network stands in for Dev's missing default.
    none = await instance.client.post(
        "/api/v1/tests/preview", json={**CROSS_DRAFT, "overrides": {"dev": {"network": None}}}
    )
    assert none.status_code == HTTPStatus.OK, none.text


async def test_a_preset_names_only_a_live_network_of_its_engine_and_engine_defaults_none(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    """One case stands for the saved layers that may name a Network: a Preset added or
    edited, refused another Engine's or a deleted one, and an Engine's defaults, which
    may name none."""
    await instance.register_stub_engine(stub_engine)
    await instance.register_engine(stub_engine.url, name="Other")
    await _networks(instance, "stub", (MAIN, "Main"), (NEXT, "Next"))
    await _networks(instance, "other", (OTHER, "Other net"))
    await delete_network(connection, "Next")
    client = instance.client

    def preset(name: str, network: str | None) -> dict:
        return {"name": name, "settings": {"network": network}}

    crossed = await client.post("/api/v1/engines/stub/presets", json=preset("A", OTHER_SHA))
    deleted = await client.post("/api/v1/engines/stub/presets", json=preset("B", NEXT_SHA))
    live = await client.post("/api/v1/engines/stub/presets", json=preset("C", MAIN_SHA))
    none = await client.post("/api/v1/engines/stub/presets", json=preset("D", None))
    edited = await client.patch(
        "/api/v1/engines/stub/presets/C", json={"settings": {"network": OTHER_SHA}}
    )
    engine = await client.put(
        "/api/v1/engines/stub/defaults/sprt", json={"dev": {"network": MAIN_SHA}}
    )

    for refused, loc, type_ in (
        (crossed, ["body", "settings", "network"], "network_not_found"),
        (deleted, ["body", "settings", "network"], "network_deleted"),
        (edited, ["body", "settings", "network"], "network_not_found"),
        (engine, ["body", "dev", "network"], "not_applicable"),
    ):
        assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
        assert [(e["loc"], e["type"]) for e in refused.json()["errors"]] == [(loc, type_)]
    assert live.status_code == HTTPStatus.CREATED, live.text
    assert none.status_code == HTTPStatus.CREATED, none.text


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


async def test_a_clone_carries_each_sides_network_and_needs_live_ones(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    await _cross_engines(instance, stub_engine)
    test = await _create(instance, {**CROSS_DRAFT, "overrides": {"dev": {"network": NEXT_SHA}}})
    # Since then, Dev's overridden Network was deleted and Base's default lost its file.
    await delete_network(connection, "Next")
    _lose_file(instance, OTHER_SHA)

    clone, draft = await _clone_draft(instance, test["id"])
    refused = await instance.client.post("/api/v1/tests/preview", json=draft)
    submitted = await instance.client.post("/api/v1/tests", json=draft)
    replaced = {**draft, "overrides": {"dev": {"network": MAIN_SHA}, "base": {"network": None}}}
    created = await instance.client.post("/api/v1/tests", json=replaced)

    assert clone["overrides"] == {"dev": {"network": NEXT_SHA}}
    assert (clone["original"]["dev.network"], clone["original"]["base.network"]) == (
        NEXT_SHA,
        OTHER_SHA,
    )
    for response in (refused, submitted):
        assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, response.text
        assert [(e["loc"], e["type"]) for e in response.json()["errors"]] == [
            (["settings", "dev", "network"], "network_deleted"),
            (["settings", "base", "network"], "network_missing"),
        ]
    # The SPA marks each from its Engine's Networks.
    listed = await instance.client.get("/api/v1/engines/stub/networks")
    assert {n["name"]: n["state"] for n in listed.json()["items"]}["Next"] == "deleted"
    assert created.status_code == HTTPStatus.CREATED, created.text
    assert (created.json()["dev_network"]["name"], created.json()["base_network"]) == (
        "Main",
        None,
    )
    # The original keeps its Networks.
    shown = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert (shown["dev_network"]["name"], shown["base_network"]["name"]) == ("Next", "Other net")


async def test_a_clone_leaves_out_a_network_its_original_did_not_use(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Dev's Override named a Network its Build profile left unused. Once that profile
    sets a variable, the clone takes Dev's Engine default rather than bringing it back."""
    await _cross_engines(instance, stub_engine)
    bundled = await instance.client.post(
        "/api/v1/engines/stub/profiles", json={"name": "bundled", "network_make_variable": None}
    )
    assert bundled.status_code == HTTPStatus.CREATED, bundled.text
    overrides = {"dev": {"profile": "bundled", "network": NEXT_SHA}}
    test = await _create(instance, {**CROSS_DRAFT, "overrides": overrides})
    edited = await instance.client.patch(
        "/api/v1/engines/stub/profiles/bundled", json={"network_make_variable": "EVALFILE"}
    )
    assert edited.status_code == HTTPStatus.OK, edited.text

    clone, draft = await _clone_draft(instance, test["id"])
    again = await _create(instance, draft)

    assert clone["overrides"] == {"dev": {"profile": "bundled"}}
    assert clone["original"]["dev.network"] is None
    assert "dev.network" in clone["changed"]
    assert again["dev_network"] == {"sha256": MAIN_SHA, "name": "Main"}


async def test_tests_and_engines_without_networks_still_work(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    test = await _create(instance, DRAFT)
    clone, draft = await _clone_draft(instance, test["id"])
    again = await _create(instance, draft)

    assert (test["dev_network"], test["base_network"]) == (None, None)
    assert test["sources"]["dev.network"] == "engine"
    assert (clone["original"]["dev.network"], clone["changed"]) == (None, [])
    assert (again["dev_network"], again["base_network"]) == (None, None)


async def test_a_test_created_before_networks_shows_and_clones_with_none(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    await instance.register_stub_engine(stub_engine)
    test = await _create(instance, DRAFT)
    # As the upgrade leaves a test created before Networks.
    await connection.execute(
        text(
            "UPDATE tests SET setting_sources = setting_sources - 'dev.network' - 'base.network'"
            " WHERE id = :id"
        ),
        {"id": test["id"]},
    )
    await _networks(instance, "stub", (MAIN, "Main"))
    await _make_default(instance, "stub", MAIN_SHA)

    shown = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    clone, draft = await _clone_draft(instance, test["id"])
    again = await _create(instance, draft)

    assert (shown["dev_network"], "dev.network" in shown["sources"]) == (None, False)
    # It played without a Network; its clone takes today's default.
    assert clone["original"]["dev.network"] is None
    assert {"dev.network", "base.network"} <= set(clone["changed"])
    assert again["dev_network"] == {"sha256": MAIN_SHA, "name": "Main"}


async def test_save_as_preset_leaves_out_a_network_only_base_overrode_on_another_engine(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await _cross_engines(instance, stub_engine)
    overrides = {"base": {"network": OTHER_SHA, "threads": 2}}

    saved = await instance.client.post(
        "/api/v1/engines/stub/presets", json={"name": "Mixed", "overrides": overrides}
    )

    assert saved.status_code == HTTPStatus.CREATED, saved.text
    # Base's Network belongs to Other, not to the stub that the Preset belongs to.
    presets = {p["name"]: p["settings"] for p in saved.json()["presets"]}
    assert presets["Mixed"] == {"threads": 2}
