"""The test defaults stack: instance defaults, Engine defaults and Presets, resolved
into a test's settings by the same resolver for the preview and for creation."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from stub_engine import StubEngineRepo

from conftest import draft, raw_worker, spsa_draft

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    import httpx2

    from conftest import Instance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

OTHER_BENCH = 4444444
# The stub engine's SPRT default Elo1, the instance's SPRT cap on games, a throughput
# edited on a live test, and an approver's priority.
STUB_ELO1 = 3
INSTANCE_CAP = 20_000
EDITED_THROUGHPUT = 50
URGENT = 5


async def test_an_admin_sets_the_instance_defaults_of_a_test_type(instance: Instance) -> None:
    await instance.create_first_admin()
    bob = await instance.join("bob")
    shipped = await bob.get("/api/v1/instance/defaults/sprt")
    settings = {**shipped.json(), "tc": "60+0.6", "elo1": 3}

    refused = await bob.put("/api/v1/instance/defaults/sprt", json=settings)
    saved = await instance.client.put("/api/v1/instance/defaults/sprt", json=settings)

    assert shipped.status_code == HTTPStatus.OK, shipped.text
    assert shipped.json()["tc"] == "10+0.1"
    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert saved.status_code == HTTPStatus.OK, saved.text
    assert (await bob.get("/api/v1/instance/defaults/sprt")).json() == settings
    # The other type's defaults are its own.
    fixed = await bob.get("/api/v1/instance/defaults/fixed_games")
    assert fixed.json()["tc"] == "10+0.1"
    log = await instance.client.get("/api/v1/audit", params={"subject_type": "instance"})
    entry = log.json()["items"][0]
    assert entry["action"] == "instance.defaults_changed"
    assert entry["details"] == {
        "type": "sprt",
        "tc": {"from": "10+0.1", "to": "60+0.6"},
        "elo1": {"from": 2, "to": 3},
    }


async def test_instance_defaults_give_every_setting_of_their_type(instance: Instance) -> None:
    await instance.create_first_admin()
    shipped = (await instance.client.get("/api/v1/instance/defaults/fixed_games")).json()
    missing = {key: value for key, value in shipped.items() if key != "tc"}

    incomplete = await instance.client.put("/api/v1/instance/defaults/fixed_games", json=missing)
    foreign = await instance.client.put(
        "/api/v1/instance/defaults/fixed_games", json={**shipped, "elo0": 0}
    )
    uncapped = await instance.client.put(
        "/api/v1/instance/defaults/fixed_games", json={**shipped, "games": None}
    )

    assert incomplete.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in incomplete.json()["errors"]] == [["body", "tc"]]
    assert [e["loc"] for e in foreign.json()["errors"]] == [["body", "elo0"]]
    assert [e["loc"] for e in uncapped.json()["errors"]] == [["body", "games"]]


async def _two_engines(instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path) -> None:
    """The stub engine, with a `patch` branch and a `tune` Build profile, and Other, a
    second Engine whose `main` has its own bench."""
    await instance.register_stub_engine(stub_engine)
    profile = await instance.client.post("/api/v1/engines/stub/profiles", json={"name": "tune"})
    assert profile.status_code == HTTPStatus.CREATED, profile.text
    other = StubEngineRepo.create(tmp_path / "hosts" / "other.git", bench=OTHER_BENCH)
    await instance.register_engine(other.url, name="Other")


async def _put(client: httpx2.AsyncClient, path: str, body: object) -> None:
    response = await client.put(path, json=body)
    assert response.status_code == HTTPStatus.OK, response.text


async def _configure_stack(instance: Instance) -> None:
    """Instance defaults for SPRT, sparse Engine defaults on both Engines and an LTC
    Preset on the stub engine."""
    client = instance.client
    shipped = (await client.get("/api/v1/instance/defaults/sprt")).json()
    await _put(client, "/api/v1/instance/defaults/sprt", {**shipped, "games": INSTANCE_CAP})
    await _put(
        client,
        "/api/v1/engines/stub/defaults/sprt",
        {"elo1": STUB_ELO1, "dev": {"threads": 2}, "base": {"profile": "tune"}},
    )
    # Other's test-wide defaults apply only when it plays Dev.
    await _put(
        client,
        "/api/v1/engines/other/defaults/sprt",
        {"tc": "1+0.01", "base": {"threads": 4, "hash": 32}},
    )
    preset = await client.post(
        "/api/v1/engines/stub/presets",
        json={"name": "LTC", "settings": {"tc": "60+0.6", "threads": 8, "hash": 64, "games": None}},
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text


MIXED_DRAFT = {
    "type": "sprt",
    "dev": {"engine": "stub", "ref": "patch"},
    "base": {"engine": "other", "ref": "main"},
}


# One tuned engine option, for an SPSA draft that resolves.
_TUNED = {"name": "Depth", "kind": "int", "start": 6, "min": 1, "max": 12, "c_end": 1, "r_end": 0.5}


@pytest.mark.parametrize("test_type", ["fixed_games", "sprt", "spsa"])
async def test_a_preview_gives_the_value_of_every_setting_it_resolved(
    instance: Instance, stub_engine: StubEngineRepo, test_type: str
) -> None:
    """Each path the preview names a layer for has its value in `settings`: a side's at
    `dev` or `base`, and an SPSA test's one configuration's at `dev`."""
    await instance.register_stub_engine(stub_engine)
    body = (
        spsa_draft(parameters=[_TUNED])
        if test_type == "spsa"
        else {**MIXED_DRAFT, "type": test_type, "base": {"engine": "stub", "ref": "main"}}
    )

    preview = await instance.client.post("/api/v1/tests/preview", json=body)

    assert preview.status_code == HTTPStatus.OK, preview.text
    settings = preview.json()["settings"]
    for path in preview.json()["sources"]:
        side, _, name = path.rpartition(".")
        values = settings[side] if side else settings
        # An SPSA test's one configuration gives its side settings without a side.
        shared = test_type == "spsa" and not side and name in settings["dev"]
        assert name in values or shared, path


async def test_a_mixed_engine_draft_resolves_through_every_layer(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    await _configure_stack(instance)

    preview = await instance.client.post(
        "/api/v1/tests/preview",
        json={
            **MIXED_DRAFT,
            "preset": "LTC",
            "overrides": {"elo0": 0, "base": {"threads": 1, "hash": 128}},
        },
    )

    assert preview.status_code == HTTPStatus.OK, preview.text
    body = preview.json()
    assert body["settings"] == {
        "tc": "60+0.6",
        "games": None,
        "elo0": 0,
        "elo1": 3,
        "elo_model": "normalized",
        "alpha": 0.05,
        "beta": 0.05,
        # An SPRT has no SPSA settings.
        "iterations": None,
        "spsa_alpha": None,
        "spsa_gamma": None,
        "a_ratio": None,
        "pairs_per_perturbation": None,
        "parameters": None,
        "scale_method": "base",
        "syzygy": None,
        "resign": None,
        "draw": None,
        "book": None,
        "save_pgns": False,
        "priority": 0,
        "throughput": 100,
        "dev": {
            "ref": "patch",
            "profile": "default",
            "network": None,
            "threads": 8,
            "hash": 64,
            "options": "",
        },
        "base": {
            "ref": "main",
            "profile": "default",
            "network": None,
            "threads": 1,
            "hash": 128,
            "options": "",
        },
        # Dev's Build profile's, which falls back to its Engine's.
        "reference_nps": 1_000_000,
    }
    assert body["sources"] == {
        "tc": "preset",
        # The Preset's "no maximum" lifts the instance's cap.
        "games": "preset",
        # Equal to the instance's default, and still an Override.
        "elo0": "override",
        "elo1": "engine",
        "elo_model": "instance",
        "alpha": "instance",
        "beta": "instance",
        "scale_method": "instance",
        "syzygy": "instance",
        "resign": "instance",
        "draw": "instance",
        "book": "instance",
        "save_pgns": "instance",
        "priority": "instance",
        "throughput": "instance",
        # Each side resolves against its own Engine: the stub engine's `tune` for Base
        # doesn't reach Other.
        "dev.profile": "engine",
        "base.profile": "engine",
        "dev.network": "engine",
        "base.network": "engine",
        # The Preset's threads apply to both sides, over each Engine's.
        "dev.threads": "preset",
        "base.threads": "override",
        "dev.hash": "preset",
        "base.hash": "override",
        "dev.options": "engine",
        "base.options": "engine",
        # Named by the draft, in place of Other's default Base ref.
        "base.ref": "override",
    }
    assert body["stack"]["base.threads"] == [
        {"source": "instance", "label": "Instance", "value": 1, "applied": True},
        {"source": "engine", "label": "Other", "value": 4, "applied": True},
        {"source": "preset", "label": "LTC", "value": 8, "applied": True},
        {"source": "override", "label": "Override", "value": 1, "applied": True},
    ]
    assert [(entry["source"], entry["value"]) for entry in body["stack"]["base.hash"]] == [
        ("instance", 16),
        ("engine", 32),
        ("preset", 64),
        ("override", 128),
    ]
    assert body["stack"]["games"] == [
        {"source": "instance", "label": "Instance", "value": INSTANCE_CAP, "applied": True},
        {"source": "preset", "label": "LTC", "value": None, "applied": True},
    ]


async def test_a_created_test_snapshots_its_settings_sources_and_overrides(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    await _configure_stack(instance)
    overrides = {"elo0": 0, "base": {"threads": 1, "hash": 128}}

    created = await instance.client.post(
        "/api/v1/tests",
        json={
            **MIXED_DRAFT,
            "preset": "LTC",
            "overrides": overrides,
            "dev": {"engine": "stub", "ref": "patch", "bench": 1234},
        },
    )
    # Later changes to the defaults leave the test as it was created.
    await _put(instance.client, "/api/v1/engines/stub/defaults/sprt", {"elo1": 5})

    assert created.status_code == HTTPStatus.CREATED, created.text
    test = (await instance.client.get(f"/api/v1/tests/{created.json()['id']}")).json()
    assert (test["engine"], test["base_engine"]) == ("stub", "other")
    assert test["dev"] == {
        "ref": "patch",
        "sha": stub_engine.sha("patch"),
        "bench": 1234,
        "bench_typed": True,
    }
    assert test["base"]["bench"] == OTHER_BENCH
    assert test["base"]["bench_typed"] is False
    assert (test["tc"], test["games"], test["dev_threads"], test["base_threads"]) == (
        "60+0.6",
        None,
        8,
        1,
    )
    assert test["sprt"]["elo0"] == 0
    assert test["sprt"]["elo1"] == STUB_ELO1
    assert (test["dev_hash"], test["base_hash"]) == (64, 128)
    assert (test["sources"]["dev.hash"], test["sources"]["base.hash"]) == ("preset", "override")
    assert test["sources"]["elo1"] == "engine"
    assert test["sources"]["elo0"] == "override"
    assert test["overrides"] == overrides
    assert test["preset"] == "LTC"
    # Priority and throughput stay editable: an edited one's source says so, and the
    # Overrides stay as the author gave them.
    edited = await instance.client.patch(
        f"/api/v1/tests/{test['id']}", json={"throughput": EDITED_THROUGHPUT, "priority": 0}
    )
    assert edited.json()["throughput"] == EDITED_THROUGHPUT
    assert edited.json()["sources"]["throughput"] == "edited"
    # Given unchanged, the priority keeps its source.
    assert edited.json()["sources"]["priority"] == "instance"
    assert edited.json()["overrides"] == overrides


async def test_explicit_no_maximum_lifts_an_inherited_cap_only_for_sprt(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    shipped = (await instance.client.get("/api/v1/instance/defaults/sprt")).json()
    await _put(
        instance.client, "/api/v1/instance/defaults/sprt", {**shipped, "games": INSTANCE_CAP}
    )
    sprt = {**DRAFT, "type": "sprt"}

    inherited = await _preview(instance, sprt)
    lifted = await _preview(instance, {**sprt, "overrides": {"games": None}})
    fixed = await instance.client.post(
        "/api/v1/tests/preview", json={**DRAFT, "overrides": {"games": None}}
    )

    assert inherited["settings"]["games"] == INSTANCE_CAP
    assert (lifted["settings"]["games"], lifted["sources"]["games"]) == (None, "override")
    assert fixed.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert fixed.json()["errors"] == [
        {
            "loc": ["settings", "games"],
            "msg": "A Fixed-games test needs a number of games.",
            "type": "value_error",
        }
    ]


async def test_resolved_settings_are_checked_together_where_they_resolve(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    # Each value is valid alone; together the bounds are too close.
    await _put(instance.client, "/api/v1/engines/stub/defaults/sprt", {"elo1": 1})
    draft = {**DRAFT, "type": "sprt", "overrides": {"elo0": 0.995}}

    preview = await instance.client.post("/api/v1/tests/preview", json=draft)
    created = await instance.client.post("/api/v1/tests", json=draft)

    for response in (preview, created):
        assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
        assert [e["loc"] for e in response.json()["errors"]] == [["settings", "elo1"]]
    assert (await instance.client.get("/api/v1/tests")).json()["total"] == 0


async def test_a_presets_build_profile_applies_only_where_the_engine_has_it(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    preset = await instance.client.post(
        "/api/v1/engines/stub/presets", json={"name": "Tuned", "settings": {"profile": "tune"}}
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text
    draft = {**MIXED_DRAFT, "type": "fixed_games", "preset": "Tuned"}

    preview = await _preview(instance, draft)
    created = await instance.client.post("/api/v1/tests", json=draft)

    # Other has no `tune`, so Base passes the Preset's over and keeps Other's default.
    assert (preview["settings"]["dev"]["profile"], preview["sources"]["dev.profile"]) == (
        "tune",
        "preset",
    )
    assert (preview["settings"]["base"]["profile"], preview["sources"]["base.profile"]) == (
        "default",
        "engine",
    )
    assert preview["stack"]["base.profile"] == [
        {"source": "engine", "label": "Other", "value": "default", "applied": True},
        {"source": "preset", "label": "Tuned", "value": "tune", "applied": False},
    ]
    assert preview["notices"] == [
        {
            "loc": ["settings", "base", "profile"],
            "msg": "Base's Engine Other has no Build profile called tune, so Tuned's "
            "doesn't apply to Base.",
            "type": "preset_profile_skipped",
        }
    ]
    assert created.status_code == HTTPStatus.CREATED, created.text
    assert (created.json()["dev_profile"], created.json()["base_profile"]) == ("tune", "default")


async def test_an_override_naming_a_profile_the_side_lacks_is_refused(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)

    response = await instance.client.post(
        "/api/v1/tests/preview", json={**MIXED_DRAFT, "overrides": {"base": {"profile": "tune"}}}
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["errors"] == [
        {
            "loc": ["settings", "base", "profile"],
            "msg": "Base's Engine Other has no Build profile called tune (Override).",
            "type": "profile_not_found",
        }
    ]


async def test_every_problem_with_a_draft_is_reported_at_once(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)

    response = await instance.client.post(
        "/api/v1/tests/preview",
        json={
            **DRAFT,
            "type": "sprt",
            "overrides": {"elo0": 1, "elo1": 1, "dev": {"profile": "nope"}},
        },
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    # Each value's problem, then the checks of settings together.
    assert [e["loc"] for e in response.json()["errors"]] == [
        ["settings", "dev", "profile"],
        ["settings", "elo1"],
    ]


async def _save_tc(instance: Instance, path: str, tc: str) -> httpx2.Response:
    """Save `tc` at one of the places settings are saved."""
    client = instance.client
    match path:
        case "instance defaults":
            shipped = (await client.get("/api/v1/instance/defaults/sprt")).json()
            return await client.put("/api/v1/instance/defaults/sprt", json={**shipped, "tc": tc})
        case "engine defaults":
            return await client.put("/api/v1/engines/stub/defaults/sprt", json={"tc": tc})
        case "preset":
            return await client.post(
                "/api/v1/engines/stub/presets", json={"name": "Fixed", "settings": {"tc": tc}}
            )
        case _:
            body = draft(
                {"engine": "stub", "dev_ref": "patch", "base_ref": "main", "tc": tc, "games": 2}
            )
            return await client.post("/api/v1/tests", json=body)


@pytest.mark.anyio  # before collection ends, or the parameters are lost
@pytest.mark.parametrize("path", ["instance defaults", "engine defaults", "preset", "overrides"])
async def test_every_place_settings_are_saved_checks_the_time_control(
    instance: Instance, stub_engine: StubEngineRepo, path: str
) -> None:
    """The unit tests in test_time_control cover which time controls are accepted and
    refused; this checks each save path uses those rules."""
    if path == "instance defaults":
        await instance.create_first_admin()
    else:
        await instance.register_stub_engine(stub_engine)

    saved = await _save_tc(instance, path, "N=25000")
    refused = await _save_tc(instance, path, "D=256")

    assert saved.is_success, saved.text
    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    [error] = refused.json()["errors"]
    assert error["loc"][-1] == "tc"
    assert "depth must be at most 255" in error["msg"]


async def test_engine_defaults_name_its_own_profiles_and_settings_of_their_type(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")

    unknown = await instance.client.put(
        "/api/v1/engines/stub/defaults/fixed_games", json={"dev": {"profile": "nope"}}
    )
    foreign = await instance.client.put(
        "/api/v1/engines/stub/defaults/fixed_games", json={"alpha": 0.1}
    )
    not_owner = await bob.put("/api/v1/engines/stub/defaults/sprt", json={"tc": "5+0.05"})

    assert [e["loc"] for e in unknown.json()["errors"]] == [["body", "dev", "profile"]]
    assert [e["loc"] for e in foreign.json()["errors"]] == [["body", "alpha"]]
    assert not_owner.status_code == HTTPStatus.FORBIDDEN
    assert (await bob.get("/api/v1/engines/stub/defaults/sprt")).json() == {}


@pytest.mark.parametrize("setting", ["priority", "throughput"])
async def test_an_owner_gives_no_scheduling_value_at_any_layer(
    instance: Instance, stub_engine: StubEngineRepo, setting: str
) -> None:
    """For an Owner who isn't an approver; an approver's and an admin's go through."""
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    vic = await instance.join("vic", role="approver")
    await instance.client.post("/api/v1/engines/stub/owners", json={"username": "bob"})
    value = {"priority": URGENT, "throughput": 300}[setting]

    default = await bob.put("/api/v1/engines/stub/defaults/sprt", json={setting: value})
    preset = await bob.post(
        "/api/v1/engines/stub/presets", json={"name": "Busy", "settings": {setting: value}}
    )
    saved_as = await bob.post(
        "/api/v1/engines/stub/presets", json={"name": "Busy", "overrides": {setting: value}}
    )
    by_approver = await vic.put("/api/v1/engines/stub/defaults/sprt", json={setting: value})
    by_admin = await instance.client.post(
        "/api/v1/engines/stub/presets", json={"name": "Busy", "overrides": {setting: value}}
    )

    for refused, field in [(default, None), (preset, "settings"), (saved_as, "overrides")]:
        assert refused.status_code == HTTPStatus.FORBIDDEN
        assert refused.json()["type"] == f"{setting}-forbidden"
        loc = ["body", setting] if field is None else ["body", field, setting]
        assert [e["loc"] for e in refused.json()["errors"]] == [loc]
    assert by_approver.status_code == HTTPStatus.OK, by_approver.text
    assert by_admin.status_code == HTTPStatus.CREATED, by_admin.text
    # Their Preset carries its value to a member's test.
    from_preset = await bob.post("/api/v1/tests/preview", json={**DRAFT, "preset": "Busy"})
    assert from_preset.json()["settings"][setting] == value


async def test_an_owner_edits_a_preset_keeping_an_approvers_throughput(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    await instance.client.post("/api/v1/engines/stub/owners", json={"username": "bob"})
    await instance.client.post(
        "/api/v1/engines/stub/presets", json={"name": "Busy", "settings": {"throughput": 300}}
    )
    path = "/api/v1/engines/stub/presets/Busy"

    kept = await bob.patch(path, json={"settings": {"throughput": 300, "tc": "60+0.6"}})
    changed = await bob.patch(path, json={"settings": {"throughput": 200, "tc": "60+0.6"}})
    dropped = await bob.patch(path, json={"settings": {"tc": "60+0.6"}})

    assert kept.status_code == HTTPStatus.OK, kept.text
    assert {changed.status_code, dropped.status_code} == {HTTPStatus.FORBIDDEN}
    assert kept.json()["presets"] == [
        {"name": "Busy", "settings": {"throughput": 300, "tc": "60+0.6"}}
    ]


async def test_an_owner_saves_a_drafts_overrides_as_a_preset(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    overrides = {"tc": "60+0.6", "dev": {"threads": 4}, "base": {"threads": 1}}

    refused = await bob.post(
        "/api/v1/engines/stub/presets", json={"name": "LTC", "overrides": overrides}
    )
    saved = await instance.client.post(
        "/api/v1/engines/stub/presets", json={"name": "LTC", "overrides": overrides}
    )
    renamed = await instance.client.patch("/api/v1/engines/stub/presets/LTC", json={"name": "Long"})
    deleted = await instance.client.delete("/api/v1/engines/stub/presets/Long")

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert saved.status_code == HTTPStatus.CREATED, saved.text
    # Its per-side values apply to both sides, so Dev's are kept and Base's left out.
    assert saved.json()["presets"] == [{"name": "LTC", "settings": {"tc": "60+0.6", "threads": 4}}]
    assert [p["name"] for p in renamed.json()["presets"]] == ["Long"]
    assert deleted.json()["presets"] == []
    log = await instance.client.get("/api/v1/audit", params={"subject_type": "engine"})
    assert [e["action"] for e in log.json()["items"][:3]] == [
        "preset.deleted",
        "preset.edited",
        "preset.created",
    ]


async def test_a_preset_saved_from_overrides_takes_bases_value_where_dev_gives_none(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    saved = await instance.client.post(
        "/api/v1/engines/stub/presets",
        json={"name": "Wide", "overrides": {"base": {"threads": 2}}},
    )

    assert saved.status_code == HTTPStatus.CREATED, saved.text
    assert saved.json()["presets"] == [{"name": "Wide", "settings": {"threads": 2}}]


DRAFT = {"dev": {"engine": "stub", "ref": "patch"}, "base": {"engine": "stub", "ref": "main"}}


async def _preview(instance: Instance, draft: Mapping[str, object]) -> dict:
    response = await instance.client.post("/api/v1/tests/preview", json=draft)
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()


async def test_a_fixed_games_draft_keeps_sprt_overrides_without_applying_them(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    overrides = {"elo0": 1, "elo1": 4}

    preview = await _preview(instance, {**DRAFT, "overrides": overrides})
    created = await instance.client.post("/api/v1/tests", json={**DRAFT, "overrides": overrides})

    assert preview["settings"]["elo0"] is None
    assert "elo0" not in preview["sources"]
    assert created.json()["sprt"] is None
    # Kept as given, so a clone as SPRT gets them back.
    assert created.json()["overrides"] == overrides


async def test_an_owner_edits_defaults_keeping_an_approvers_scheduling(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")
    await instance.client.post("/api/v1/engines/stub/owners", json={"username": "bob"})
    scheduling = {"priority": 5, "throughput": 300}
    await _put(instance.client, "/api/v1/engines/stub/defaults/sprt", scheduling)
    path = "/api/v1/engines/stub/defaults/sprt"

    kept = await bob.put(path, json={**scheduling, "tc": "60+0.6"})
    dropped = await bob.put(path, json={"priority": 5, "tc": "60+0.6"})

    assert kept.status_code == HTTPStatus.OK, kept.text
    assert dropped.status_code == HTTPStatus.FORBIDDEN
    assert dropped.json()["type"] == "throughput-forbidden"
    assert (await bob.get(path)).json() == {**scheduling, "tc": "60+0.6"}


async def test_saved_defaults_flow_into_the_next_preview_for_their_writers_only(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    preset = await instance.client.post(
        "/api/v1/engines/stub/presets", json={"name": "LTC", "settings": {"tc": "60+0.6"}}
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text
    bob = await instance.join("bob")
    carol = await instance.join("carol")
    await instance.client.post("/api/v1/engines/stub/owners", json={"username": "bob"})
    draft = {**DRAFT, "type": "sprt"}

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


async def test_a_draft_names_a_preset_of_devs_engine(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    response = await instance.client.post("/api/v1/tests/preview", json={**DRAFT, "preset": "Nope"})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in response.json()["errors"]] == [["body", "preset"]]


async def _tune_in_defaults_and_a_preset(instance: Instance, stub_engine: StubEngineRepo) -> None:
    """The stub engine, whose `tune` Build profile its SPRT defaults name for Base and
    its LTC Preset names."""
    await instance.register_stub_engine(stub_engine)
    await instance.client.post("/api/v1/engines/stub/profiles", json={"name": "tune"})
    await _put(
        instance.client,
        "/api/v1/engines/stub/defaults/sprt",
        {"tc": "60+0.6", "base": {"profile": "tune", "threads": 2}},
    )
    preset = await instance.client.post(
        "/api/v1/engines/stub/presets",
        json={"name": "LTC", "settings": {"profile": "tune", "threads": 8}},
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text


async def test_renaming_a_build_profile_renames_it_in_defaults_and_presets(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await _tune_in_defaults_and_a_preset(instance, stub_engine)
    built = await _create(instance, {**DRAFT, "type": "sprt"})

    renamed = await instance.client.patch(
        "/api/v1/engines/stub/profiles/tune", json={"name": "tuning"}
    )

    assert renamed.status_code == HTTPStatus.OK, renamed.text
    assert renamed.json()["presets"] == [
        {"name": "LTC", "settings": {"profile": "tuning", "threads": 8}}
    ]
    defaults = await instance.client.get("/api/v1/engines/stub/defaults/sprt")
    assert defaults.json() == {"tc": "60+0.6", "base": {"profile": "tuning", "threads": 2}}
    preview = await _preview(instance, {**DRAFT, "type": "sprt", "preset": "LTC"})
    assert preview["settings"]["base"]["profile"] == "tuning"
    log = await instance.client.get("/api/v1/audit", params={"subject_type": "engine"})
    assert log.json()["items"][0]["details"] == {
        "profile": "tune",
        "name": {"from": "tune", "to": "tuning"},
        "renamed_in": {
            "SPRT defaults": {"base.profile": {"from": "tune", "to": "tuning"}},
            "Preset LTC": {"profile": {"from": "tune", "to": "tuning"}},
        },
    }
    # Tests already built with it keep the name they were created with.
    assert (await instance.client.get(f"/api/v1/tests/{built['id']}")).json()["base_profile"] == (
        "tune"
    )


async def test_a_build_profile_named_by_defaults_or_a_preset_stays(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await _tune_in_defaults_and_a_preset(instance, stub_engine)

    refused = await instance.client.delete("/api/v1/engines/stub/profiles/tune")
    await _put(instance.client, "/api/v1/engines/stub/defaults/sprt", {"tc": "60+0.6"})
    await instance.client.delete("/api/v1/engines/stub/presets/LTC")
    deleted = await instance.client.delete("/api/v1/engines/stub/profiles/tune")

    assert refused.status_code == HTTPStatus.CONFLICT
    assert refused.json()["type"] == "build-profile-in-use"
    assert refused.json()["detail"] == (
        "The SPRT defaults and Preset LTC name tune, so it stays. Change them first."
    )
    assert deleted.status_code == HTTPStatus.OK, deleted.text
    assert [p["name"] for p in deleted.json()["build_profiles"]] == ["default"]


async def _create(instance: Instance, draft: Mapping[str, object]) -> dict:
    response = await instance.client.post("/api/v1/tests", json=draft)
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()


async def test_the_base_revision_defaults_to_its_engines_default_base_ref(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    other_main = await instance.client.get("/api/v1/engines/other/revision", params={"ref": "main"})
    draft = {**MIXED_DRAFT, "base": {"engine": "other"}}

    preview = await _preview(instance, draft)
    test = await _create(instance, draft)
    given = await _preview(instance, MIXED_DRAFT)

    # Base's Engine gives it, unless the draft names one.
    assert (preview["settings"]["base"]["ref"], preview["sources"]["base.ref"]) == (
        "main",
        "engine",
    )
    assert preview["stack"]["base.ref"] == [
        {"source": "engine", "label": "Other", "value": "main", "applied": True}
    ]
    assert given["sources"]["base.ref"] == "override"
    assert preview["settings"]["dev"]["ref"] == "patch"
    assert "dev.ref" not in preview["sources"]
    assert test["base"]["ref"] == "main"
    assert test["base"]["sha"] == other_main.json()["sha"]
    assert test["sources"]["base.ref"] == "engine"


async def test_a_test_keeps_its_title_and_description_outside_the_stack(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    draft = {**MIXED_DRAFT, "title": "Faster movegen", "description": "Unrolls the loop."}

    test = await _create(instance, draft)
    untitled = await _create(instance, MIXED_DRAFT)

    assert (test["title"], test["description"]) == ("Faster movegen", "Unrolls the loop.")
    assert "title" not in test["sources"]
    assert (untitled["title"], untitled["description"]) == ("", "")


async def test_a_draft_previews_before_its_dev_revision_is_typed(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    draft = {**MIXED_DRAFT, "dev": {"engine": "stub"}}

    preview = await _preview(instance, draft)
    refused = await instance.client.post("/api/v1/tests", json=draft)

    assert preview["settings"]["dev"]["ref"] is None
    assert preview["settings"]["tc"] == "10+0.1"
    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in refused.json()["errors"]] == [["body", "dev", "ref"]]


async def test_extra_options_replace_the_whole_field_and_blank_is_an_override(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await _put(
        instance.client,
        "/api/v1/engines/stub/defaults/fixed_games",
        {"dev": {"options": "ABC=1 XYZ=2 QWE=3"}, "base": {"options": "Other=true"}},
    )
    inherited = await _preview(instance, DRAFT)
    assert inherited["settings"]["dev"]["options"] == "ABC=1 XYZ=2 QWE=3"
    assert inherited["sources"]["dev.options"] == "engine"
    replaced = await _preview(
        instance, {**DRAFT, "overrides": {"dev": {"options": "XYZ=5"}, "base": {"options": ""}}}
    )
    assert replaced["settings"]["dev"]["options"] == "XYZ=5"
    assert replaced["settings"]["base"]["options"] == ""
    assert replaced["sources"]["base.options"] == "override"
    assert [(e["source"], e["value"]) for e in replaced["stack"]["dev.options"]] == [
        ("engine", "ABC=1 XYZ=2 QWE=3"),
        ("override", "XYZ=5"),
    ]
    # Reset removes the Override, restoring both the inherited value and its source.
    reset = await _preview(instance, DRAFT)
    assert reset["settings"]["base"]["options"] == "Other=true"
    assert reset["sources"]["base.options"] == "engine"


async def test_extra_options_preset_snapshots_batches_and_clones(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    preset = await instance.client.post(
        "/api/v1/engines/stub/presets",
        json={"name": "Options", "settings": {"options": "Contempt=10 UCI_ShowWDL=true"}},
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text
    preview = await _preview(instance, {**DRAFT, "preset": "Options"})
    for side in ("dev", "base"):
        assert preview["settings"][side]["options"] == "Contempt=10 UCI_ShowWDL=true"
        assert preview["sources"][f"{side}.options"] == "preset"
    overrides = {"base": {"options": ""}}
    test = await _create(instance, {**DRAFT, "preset": "Options", "overrides": overrides})
    assert test["dev_options"] == "Contempt=10 UCI_ShowWDL=true"
    assert test["base_options"] == ""
    assert test["sources"]["base.options"] == "override"
    changed = await instance.client.patch(
        "/api/v1/engines/stub/presets/Options",
        json={"settings": {"options": "Contempt=20"}},
    )
    assert changed.status_code == HTTPStatus.OK, changed.text
    saved = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert saved["dev_options"] == test["dev_options"]
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        assert batch["dev_options"] == test["dev_options"]
        assert batch["base_options"] == ""
    clone = (await instance.client.get(f"/api/v1/tests/{test['id']}/clone")).json()
    assert clone["overrides"] == overrides
    assert clone["original"]["base.options"] == ""
    cloned = await _preview(
        instance, {**DRAFT, "preset": clone["preset"], "overrides": clone["overrides"]}
    )
    assert cloned["settings"]["base"]["options"] == ""
    assert "dev.options" in clone["changed"]
    assert "base.options" not in clone["changed"]


async def test_extra_options_are_checked_on_save_at_the_field(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    refused = await instance.client.put(
        "/api/v1/engines/stub/defaults/fixed_games",
        json={"dev": {"options": "hAsH=32"}, "base": {"options": "not-an-option"}},
    )
    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    errors = refused.json()["errors"]
    assert errors[0]["loc"] == ["body", "dev", "options"]
    assert "Hash setting" in errors[0]["msg"]
    assert errors[1]["loc"] == ["body", "base", "options"]
    assert "name=value" in errors[1]["msg"]
    refused_preset = await instance.client.post(
        "/api/v1/engines/stub/presets",
        json={"name": "Bad", "settings": {"options": "Threads=2"}},
    )
    assert refused_preset.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert refused_preset.json()["errors"][0]["loc"] == ["body", "settings", "options"]
    refused_override = await instance.client.post(
        "/api/v1/tests",
        json={**DRAFT, "overrides": {"dev": {"options": "SyzygyPath=/tmp"}}},
    )
    assert refused_override.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert refused_override.json()["errors"][0]["loc"] == ["body", "overrides", "dev", "options"]
    shipped = (await instance.client.get("/api/v1/instance/defaults/fixed_games")).json()
    assert "options" not in shipped
    forbidden = await instance.client.put(
        "/api/v1/instance/defaults/fixed_games",
        json={**shipped, "options": ""},
    )
    assert forbidden.status_code == HTTPStatus.UNPROCESSABLE_CONTENT


async def test_adjudication_rules_default_off_and_resolve_independently_through_layers(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await _two_engines(instance, stub_engine, tmp_path)
    # Both rules are off by default across every test type.
    for test_type in ("fixed_games", "sprt", "spsa"):
        shipped = (await instance.client.get(f"/api/v1/instance/defaults/{test_type}")).json()
        assert shipped["resign"] is None
        assert shipped["draw"] is None

    inst_resign = {"move_count": 3, "score": 600, "two_sided": False}
    inst_draw = {"move_number": 34, "move_count": 8, "score": 20}
    shipped = (await instance.client.get("/api/v1/instance/defaults/sprt")).json()
    await _put(
        instance.client,
        "/api/v1/instance/defaults/sprt",
        {**shipped, "resign": inst_resign, "draw": inst_draw},
    )

    # Dev's Engine overrides resign and leaves draw omitted (inherits instance).
    # Base's Engine's test-wide settings never apply.
    eng_resign = {"move_count": 4, "score": 500, "two_sided": True}
    await _put(
        instance.client,
        "/api/v1/engines/stub/defaults/sprt",
        {"resign": eng_resign},
    )
    await _put(
        instance.client,
        "/api/v1/engines/other/defaults/sprt",
        {"resign": None, "draw": None},
    )
    inherited = await _preview(instance, MIXED_DRAFT)
    assert inherited["settings"]["resign"] == eng_resign
    assert inherited["sources"]["resign"] == "engine"
    assert inherited["settings"]["draw"] == inst_draw
    assert inherited["sources"]["draw"] == "instance"

    # Preset explicitly disables resign while overriding draw; Syzygy stays independent.
    preset_draw = {"move_number": 40, "move_count": 6, "score": 10}
    syzygy_pieces = 5
    preset = await instance.client.post(
        "/api/v1/engines/stub/presets",
        json={
            "name": "Adj",
            "settings": {"resign": None, "draw": preset_draw, "syzygy": syzygy_pieces},
        },
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text
    from_preset = await _preview(instance, {**MIXED_DRAFT, "preset": "Adj"})
    assert from_preset["settings"]["resign"] is None
    assert from_preset["sources"]["resign"] == "preset"
    assert from_preset["settings"]["draw"] == preset_draw
    assert from_preset["sources"]["draw"] == "preset"
    assert from_preset["settings"]["syzygy"] == syzygy_pieces

    # Override turns resign back on and explicitly disables draw.
    override_resign = {"move_count": 5, "score": 700, "two_sided": False}
    overridden = await _preview(
        instance,
        {
            **MIXED_DRAFT,
            "preset": "Adj",
            "overrides": {"resign": override_resign, "draw": None},
        },
    )
    assert overridden["settings"]["resign"] == override_resign
    assert overridden["sources"]["resign"] == "override"
    assert overridden["settings"]["draw"] is None
    assert overridden["sources"]["draw"] == "override"
    assert overridden["settings"]["syzygy"] == syzygy_pieces
    assert [(e["source"], e["value"]) for e in overridden["stack"]["resign"]] == [
        ("instance", inst_resign),
        ("engine", eng_resign),
        ("preset", None),
        ("override", override_resign),
    ]
    assert [(e["source"], e["value"]) for e in overridden["stack"]["draw"]] == [
        ("instance", inst_draw),
        ("preset", preset_draw),
        ("override", None),
    ]


async def test_adjudication_rules_snapshot_carry_to_batches_and_clone(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    # Default test snapshots both rules as None and sends None on its Batch.
    plain = await _create(instance, DRAFT)
    assert plain["resign"] is None
    assert plain["draw"] is None
    assert plain["sources"]["resign"] == "instance"
    assert plain["sources"]["draw"] == "instance"

    preset_resign = {"move_count": 3, "score": 600, "two_sided": True}
    preset_draw = {"move_number": 34, "move_count": 8, "score": 20}
    preset = await instance.client.post(
        "/api/v1/engines/stub/presets",
        json={"name": "Fast", "settings": {"resign": preset_resign, "draw": preset_draw}},
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text

    # Create a test inheriting resign from Preset and explicitly disabling draw.
    overrides = {"draw": None}
    test = await _create(instance, {**DRAFT, "preset": "Fast", "overrides": overrides})
    assert test["resign"] == preset_resign
    assert test["draw"] is None
    assert test["sources"]["resign"] == "preset"
    assert test["sources"]["draw"] == "override"

    # Editing the Preset afterwards doesn't change the saved test.
    updated_resign = {"move_count": 4, "score": 700, "two_sided": False}
    patched = await instance.client.patch(
        "/api/v1/engines/stub/presets/Fast",
        json={"settings": {"resign": updated_resign, "draw": preset_draw}},
    )
    assert patched.status_code == HTTPStatus.OK, patched.text
    saved = (await instance.client.get(f"/api/v1/tests/{test['id']}")).json()
    assert saved["resign"] == preset_resign
    assert saved["draw"] is None

    # Worker Batch carries the test's saved rules.
    await instance.client.post(f"/api/v1/tests/{plain['id']}/pause")
    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=1) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        assert batch["test_id"] == test["id"]
        assert batch["resign"] == preset_resign
        assert batch["draw"] is None

    # Cloning carries over explicit Overrides and flags re-resolved Preset changes.
    clone = (await instance.client.get(f"/api/v1/tests/{test['id']}/clone")).json()
    assert clone["overrides"] == overrides
    assert clone["original"]["resign"] == preset_resign
    assert clone["original"]["draw"] is None
    assert "resign" in clone["changed"]
    assert "draw" not in clone["changed"]


async def test_adjudication_rules_are_validated_at_each_field(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    refused = await instance.client.post(
        "/api/v1/tests",
        json={
            **DRAFT,
            "overrides": {
                "resign": {"move_count": 0, "score": 0, "two_sided": False},
                "draw": {"move_number": 0, "move_count": 0, "score": -1},
            },
        },
    )
    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    locs = {tuple(e["loc"]) for e in refused.json()["errors"]}
    assert ("body", "overrides", "resign", "move_count") in locs
    assert ("body", "overrides", "resign", "score") in locs
    assert ("body", "overrides", "draw", "move_number") in locs
    assert ("body", "overrides", "draw", "move_count") in locs
    assert ("body", "overrides", "draw", "score") in locs

    # Draw score of 0 cp is valid.
    zero_draw = await _preview(
        instance,
        {**DRAFT, "overrides": {"draw": {"move_number": 40, "move_count": 6, "score": 0}}},
    )
    assert zero_draw["settings"]["draw"] == {"move_number": 40, "move_count": 6, "score": 0}

    # Invalid values on a Preset report their field paths under body.settings.
    bad_preset = await instance.client.post(
        "/api/v1/engines/stub/presets",
        json={"name": "BadAdj", "settings": {"resign": {"move_count": 3, "score": -10}}},
    )
    assert bad_preset.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert bad_preset.json()["errors"][0]["loc"] == ["body", "settings", "resign", "score"]


async def test_the_api_names_the_setting_paths_it_keys_settings_by(instance: Instance) -> None:
    """So the generated client can tell a setting's path from a misspelt one."""
    await instance.create_first_admin()
    schemas = (await instance.client.get("/api/v1/openapi.json")).json()["components"]["schemas"]
    path = {"$ref": "#/components/schemas/SettingPath"}

    paths = schemas["SettingPath"]["enum"]
    # A test-wide setting, a side's, an SPSA test's one configuration's, and Base's Revision.
    assert {"tc", "dev.threads", "base.profile", "threads", "base.ref"} <= set(paths)
    assert "ref" not in paths
    assert "dev.ref" not in paths
    assert schemas["Test"]["properties"]["sources"]["propertyNames"] == path
    preview = schemas["TestPreview"]["properties"]
    assert preview["sources"]["propertyNames"] == path
    assert preview["stack"]["propertyNames"] == path
    clone = schemas["TestClone"]["properties"]
    assert clone["original"]["propertyNames"] == {"$ref": "#/components/schemas/ClonedPath"}
    assert clone["changed"]["items"] == {"$ref": "#/components/schemas/ClonedPath"}
    assert schemas["ClonedPath"]["enum"] == [*paths, "reference_nps"]
