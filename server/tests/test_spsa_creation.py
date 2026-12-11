"""Members configure and create SPSA tests through the defaults stack.

SPSA tests resolve like any test: the instance's SPSA defaults, then each side's
Engine's, then a Preset, then the Overrides. The tuned parameters come from an Engine,
a Preset or the Overrides, never from the instance. Creation fixes the schedule's
constants and starts θ at each parameter's start.

The worked example from `test_spsa.py`: 100 Iterations, alpha = gamma = 0.5 and A-ratio 0.21
give A = 21, and a parameter with c_end = 2 and r_end = 0.25 then has c = 2 · √100 = 20
and a = 0.25 · 2² · √121 = 11.
"""

import hashlib
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from test_networks import upload
from test_spsa_perturbations import progress

from conftest import PATCH_BENCH, draft, edit_instance_defaults, spsa_draft
from plyforge import spsa

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance

pytestmark = pytest.mark.anyio

FUTILITY = {
    "name": "Futility",
    "kind": "float",
    "start": 50,
    "min": 0,
    "max": 100,
    "c_end": 2,
    "r_end": 0.25,
}
DEPTH = {"name": "Depth", "kind": "int", "start": 6, "min": 1, "max": 12, "c_end": 1, "r_end": 0.5}
ITERATIONS = 100
# The A-ratio the instance's SPSA defaults ship with.
SHIPPED_A_RATIO = 0.1
WORKED = {"iterations": ITERATIONS, "spsa_alpha": 0.5, "spsa_gamma": 0.5, "a_ratio": 0.21}


async def test_a_member_creates_an_spsa_test_with_its_constants_fixed(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")

    created = await bob.post("/api/v1/tests", json=spsa_draft(parameters=[FUTILITY], **WORKED))

    assert created.status_code == HTTPStatus.CREATED, created.text
    test = created.json()
    assert (test["type"], test["games"]) == ("spsa", 200)
    settings = test["spsa"]
    assert settings["iterations"] == ITERATIONS
    assert (settings["spsa_alpha"], settings["spsa_gamma"], settings["a_ratio"]) == (
        0.5,
        0.5,
        0.21,
    )
    assert settings["a_offset"] == pytest.approx(21)
    assert settings["pairs_per_perturbation"] is None
    [parameter] = settings["parameters"]
    assert {key: parameter[key] for key in FUTILITY} == FUTILITY
    assert (parameter["c"], parameter["a"]) == (pytest.approx(20), pytest.approx(11))
    assert test["sources"]["parameters"] == "override"
    assert test["sources"]["spsa_alpha"] == "override"
    state = await progress(connection, test["id"])
    assert (state.theta, state.iterations) == ((50.0,), 0)


async def test_the_instance_ships_the_spsa_modules_schedule_defaults(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    shipped = await instance.client.get("/api/v1/instance/defaults/spsa")

    assert shipped.status_code == HTTPStatus.OK, shipped.text
    defaults = shipped.json()
    settings = spsa.Settings(iterations=defaults["iterations"])
    assert (defaults["spsa_alpha"], defaults["spsa_gamma"], defaults["a_ratio"]) == (
        settings.alpha,
        settings.gamma,
        settings.a_ratio,
    )
    assert defaults["pairs_per_perturbation"] is None
    assert "parameters" not in defaults


async def test_the_parameters_come_from_an_engine_never_the_instance(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    client = instance.client
    without = await client.post("/api/v1/tests/preview", json=spsa_draft())

    on_instance = await edit_instance_defaults(client, "spsa", parameters=[FUTILITY])
    on_engine = await client.put(
        "/api/v1/engines/stub/defaults/spsa", json={"parameters": [FUTILITY, DEPTH]}
    )
    preview = await client.post("/api/v1/tests/preview", json=spsa_draft())

    assert without.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in without.json()["errors"]] == [["settings", "parameters"]]
    assert on_instance.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in on_instance.json()["errors"]] == [["body", "parameters"]]
    assert on_engine.status_code == HTTPStatus.OK, on_engine.text
    assert preview.status_code == HTTPStatus.OK, preview.text
    body = preview.json()
    assert [p["name"] for p in body["settings"]["parameters"]] == ["Futility", "Depth"]
    assert body["sources"]["parameters"] == "engine"
    assert body["sources"]["spsa_alpha"] == "instance"
    assert body["settings"]["games"] is None


async def test_a_preview_refused_for_its_settings_carries_what_resolved(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """A new SPSA test starts without Parameters, which no default gives: the form
    still shows the defaults that did resolve, from the refusal's partial preview."""
    await instance.register_stub_engine(stub_engine)

    refused = await instance.client.post("/api/v1/tests/preview", json=spsa_draft())

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
    body = refused.json()
    assert [e["loc"] for e in body["errors"]] == [["settings", "parameters"]]
    settings = body["preview"]["settings"]
    assert settings["parameters"] is None
    assert (settings["iterations"], settings["spsa_alpha"], settings["spsa_gamma"]) == (
        10_000,
        0.602,
        0.101,
    )
    assert settings["a_ratio"] == SHIPPED_A_RATIO
    sources = body["preview"]["sources"]
    schedule = ("iterations", "spsa_alpha", "spsa_gamma", "a_ratio")
    assert {sources[name] for name in schedule} == {"instance"}
    assert "parameters" not in sources
    assert "parameters" not in body["preview"]["stack"]


async def test_a_draft_refused_before_it_resolves_carries_no_preview(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    body = spsa_draft(parameters=[FUTILITY], preset="Nowhere")

    for endpoint in ("/api/v1/tests/preview", "/api/v1/tests"):
        refused = await instance.client.post(endpoint, json=body)
        assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
        assert [e["loc"] for e in refused.json()["errors"]] == [["body", "preset"]]
        assert "preview" not in refused.json()


async def test_a_scheduling_override_a_member_may_not_set_previews_nothing(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Refused for who gives it, not for its settings: no preview, even beside a setting
    that no default gives."""
    await instance.register_stub_engine(stub_engine)
    bob = await instance.join("bob")

    refused = await bob.post("/api/v1/tests/preview", json=spsa_draft(priority=5))

    assert refused.status_code == HTTPStatus.FORBIDDEN, refused.text
    assert refused.json()["type"] == "priority-forbidden"
    assert "preview" not in refused.json()


async def test_creation_refused_for_its_settings_carries_no_preview(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    refused = await instance.client.post("/api/v1/tests", json=spsa_draft())

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
    assert [e["loc"] for e in refused.json()["errors"]] == [["settings", "parameters"]]
    assert "preview" not in refused.json()


# Each parameter is checked by `spsa.Schedule.derive`, whose refusals `test_spsa` covers:
# "start" stands for them all here.
@pytest.mark.parametrize(
    ("parameters", "loc", "message"),
    [
        pytest.param([{**FUTILITY, "name": "HASH"}], [0, "name"], "worker", id="hash"),
        pytest.param([FUTILITY, {**DEPTH, "name": "futility"}], [], "twice", id="twice"),
        pytest.param([{**FUTILITY, "name": "Move Overhead"}], [0, "name"], "pattern", id="space"),
        pytest.param([{**FUTILITY, "start": 101}], [0], "within the bounds", id="start"),
        pytest.param([], [], "at least 1", id="none"),
        pytest.param([{**FUTILITY, "name": "Tune,Factor"}], [0, "name"], "pattern", id="comma"),
    ],
)
async def test_creation_refuses_parameters_with_no_sensible_schedule(
    instance: Instance,
    parameters: list[dict[str, object]],
    loc: list[str | int],
    message: str,
) -> None:
    await instance.create_first_admin()  # refused before any Engine is looked up

    created = await instance.client.post("/api/v1/tests", json=spsa_draft(parameters=parameters))

    assert created.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    [error] = created.json()["errors"]
    assert error["loc"] == ["body", "overrides", "parameters", *loc]
    assert message in error["msg"]


# `test_spsa` covers each schedule setting `spsa.Schedule.derive` refuses; alpha stands
# for them here.
@pytest.mark.parametrize(
    ("setting", "value", "message"),
    [
        pytest.param("spsa_alpha", -0.1, "negative", id="alpha"),
        pytest.param("pairs_per_perturbation", 0, "greater than or equal to 1", id="pairs"),
    ],
)
async def test_creation_refuses_schedule_settings_with_no_sensible_schedule(
    instance: Instance, setting: str, value: float, message: str
) -> None:
    await instance.create_first_admin()  # refused before any Engine is looked up

    created = await instance.client.post(
        "/api/v1/tests", json=spsa_draft(parameters=[FUTILITY], **{setting: value})
    )

    assert created.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    [error] = created.json()["errors"]
    assert error["loc"] == ["body", "overrides", setting]
    assert message in error["msg"]


async def test_settings_of_other_types_dont_apply_to_spsa_tests(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    client = instance.client

    spsa_games = await client.put("/api/v1/engines/stub/defaults/spsa", json={"games": 20})
    sprt_iterations = await client.put(
        "/api/v1/engines/stub/defaults/sprt", json={"iterations": 20}
    )

    assert [e["msg"] for e in spsa_games.json()["errors"]] == [
        "Games applies only to Fixed-games and SPRT tests."
    ]
    assert [e["msg"] for e in sprt_iterations.json()["errors"]] == [
        "Iterations applies only to SPSA tests."
    ]


async def test_pairs_per_perturbation_follows_the_stack_and_defaults_to_automatic(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    await instance.register_stub_engine(stub_engine)
    client = instance.client
    engine = await client.put(
        "/api/v1/engines/stub/defaults/spsa",
        json={"parameters": [FUTILITY], "pairs_per_perturbation": 8},
    )
    preset = await client.post(
        "/api/v1/engines/stub/presets",
        json={"name": "Short", "settings": {"pairs_per_perturbation": None}},
    )

    from_engine = await client.post("/api/v1/tests", json=spsa_draft())
    from_preset = await client.post("/api/v1/tests", json=spsa_draft(preset="Short"))
    overridden = await client.post(
        "/api/v1/tests", json=spsa_draft(preset="Short", pairs_per_perturbation=2)
    )

    assert engine.status_code == HTTPStatus.OK, engine.text
    assert preset.status_code == HTTPStatus.CREATED, preset.text
    tests = [r.json() for r in (from_engine, from_preset, overridden)]
    assert [t["spsa"]["pairs_per_perturbation"] for t in tests] == [8, None, 2]
    assert [t["sources"]["pairs_per_perturbation"] for t in tests] == [
        "engine",
        "preset",
        "override",
    ]


async def test_a_clone_flags_spsa_settings_the_defaults_now_resolve_otherwise(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    client = instance.client
    await client.put("/api/v1/engines/stub/defaults/spsa", json={"parameters": [FUTILITY]})
    created = await client.post("/api/v1/tests", json=spsa_draft(iterations=ITERATIONS))
    assert created.status_code == HTTPStatus.CREATED, created.text
    await client.put(
        "/api/v1/engines/stub/defaults/spsa",
        json={"parameters": [FUTILITY, DEPTH], "spsa_gamma": 0},
    )

    clone = await client.get(f"/api/v1/tests/{created.json()['id']}/clone")

    assert clone.status_code == HTTPStatus.OK, clone.text
    body = clone.json()
    assert body["type"] == "spsa"
    assert body["overrides"]["iterations"] == ITERATIONS
    assert body["original"]["parameters"] == [FUTILITY]
    assert body["original"]["iterations"] == ITERATIONS
    assert body["original"]["a_ratio"] == SHIPPED_A_RATIO
    assert body["original"]["pairs_per_perturbation"] is None
    assert body["changed"] == ["spsa_gamma", "parameters"]


async def test_preview_and_creation_refuse_a_schedule_too_large_to_compute(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """Preview and creation resolve a draft the same way: creation stands for both."""
    await instance.register_stub_engine(stub_engine)
    # 100^200 is beyond a float, though gamma = 200 alone gives a schedule over one Iteration.
    body = spsa_draft(parameters=[FUTILITY], iterations=ITERATIONS, spsa_gamma=200)

    refused = await instance.client.post("/api/v1/tests", json=body)

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
    [error] = refused.json()["errors"]
    assert error["loc"] == ["settings", "spsa_gamma"]
    assert "too large" in error["msg"]


async def test_fixed_options_cannot_clash_with_tuned_parameters(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    body = spsa_draft(parameters=[FUTILITY], options='" fUtility "=10')
    for endpoint in ("/api/v1/tests/preview", "/api/v1/tests"):
        refused = await instance.client.post(endpoint, json=body)
        assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
        assert [e["loc"] for e in refused.json()["errors"]] == [["settings", "options"]]
        assert "tuned parameter" in refused.json()["errors"][0]["msg"]


async def test_an_spsa_test_plays_one_configuration_on_both_sides(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    body = spsa_draft(
        bench=PATCH_BENCH, parameters=[FUTILITY], threads=2, hash=32, options="Contempt=10"
    )

    created = await instance.client.post("/api/v1/tests", json=body)

    assert created.status_code == HTTPStatus.CREATED, created.text
    test = created.json()
    assert test["dev"] == test["base"]
    assert (test["dev"]["ref"], test["dev"]["bench"]) == ("patch", PATCH_BENCH)
    assert test["engine"] == test["base_engine"] == "stub"
    for setting in ("profile", "threads", "hash", "options", "network"):
        assert test[f"dev_{setting}"] == test[f"base_{setting}"], setting
    assert (test["dev_threads"], test["dev_hash"], test["dev_options"]) == (2, 32, "Contempt=10")
    assert test["sources"]["dev.threads"] == test["sources"]["base.threads"] == "override"


async def test_the_preview_resolves_one_configuration_for_both_sides(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await instance.client.put(
        "/api/v1/engines/stub/defaults/spsa",
        json={"parameters": [FUTILITY], "dev": {"hash": 64}},
    )

    preview = await instance.client.post(
        "/api/v1/tests/preview", json=spsa_draft(ref=None, threads=2)
    )

    assert preview.status_code == HTTPStatus.OK, preview.text
    body = preview.json()
    settings = body["settings"]
    assert settings["dev"] == settings["base"]
    assert (settings["dev"]["ref"], settings["dev"]["threads"], settings["dev"]["hash"]) == (
        None,
        2,
        64,
    )
    assert (body["sources"]["threads"], body["sources"]["hash"]) == ("override", "engine")
    assert not [path for path in body["sources"] if path.startswith(("dev.", "base."))]


# Each refused shape stands for its kind: Base stands for any separate side, which one
# check refuses, and sided Overrides for side-specific settings.
@pytest.mark.parametrize(
    ("change", "loc"),
    [
        pytest.param({"base": {"engine": "stub", "ref": "main"}}, ["body", "base"], id="side"),
        pytest.param(
            {"overrides": {"parameters": [FUTILITY], "base": {"threads": 2}}},
            ["body", "overrides", "base"],
            id="sided-overrides",
        ),
    ],
)
async def test_spsa_drafts_refuse_separate_dev_and_base_configurations(
    instance: Instance, change: dict[str, object], loc: list[str]
) -> None:
    await instance.create_first_admin()  # refused before any Engine is looked up
    body = {**spsa_draft(parameters=[FUTILITY]), **change}

    for endpoint in ("/api/v1/tests/preview", "/api/v1/tests"):
        refused = await instance.client.post(endpoint, json=body)

        assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
        assert [e["loc"] for e in refused.json()["errors"]] == [loc]


async def test_other_types_refuse_one_shared_configuration(instance: Instance) -> None:
    """The shapes SPSA takes, which a Fixed-games or SPRT draft gives per side."""
    await instance.create_first_admin()
    shared = {**spsa_draft(), "type": "sprt"}
    flat = draft({"engine": "stub", "dev_ref": "patch", "base_ref": "main", "threads": 2})

    refused_shared = await instance.client.post("/api/v1/tests/preview", json=shared)
    refused_flat = await instance.client.post("/api/v1/tests/preview", json=flat)

    assert refused_shared.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in refused_shared.json()["errors"]] == [
        ["body", "tuned"],
        ["body", "dev"],
        ["body", "base"],
    ]
    assert refused_flat.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in refused_flat.json()["errors"]] == [["body", "overrides", "threads"]]


async def test_a_clone_of_an_spsa_test_gives_its_one_configuration(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    client = instance.client
    body = spsa_draft(
        bench=PATCH_BENCH,
        parameters=[FUTILITY],
        iterations=ITERATIONS,
        threads=2,
        title="Tune futility",
    )
    created = await client.post("/api/v1/tests", json=body)
    assert created.status_code == HTTPStatus.CREATED, created.text

    clone = await client.get(f"/api/v1/tests/{created.json()['id']}/clone")

    assert clone.status_code == HTTPStatus.OK, clone.text
    cloned = clone.json()
    assert cloned["tuned"] == {"engine": "stub", "ref": "patch", "bench": PATCH_BENCH}
    assert (cloned["dev"], cloned["base"]) == (None, None)
    assert cloned["overrides"] == {"parameters": [FUTILITY], "iterations": ITERATIONS, "threads": 2}
    assert (cloned["original"]["threads"], cloned["original"]["iterations"]) == (2, ITERATIONS)
    assert not [path for path in cloned["original"] if path.startswith(("dev.", "base."))]
    assert cloned["changed"] == []
    again = {
        "type": cloned["type"],
        "tuned": cloned["tuned"],
        "preset": cloned["preset"],
        "overrides": cloned["overrides"],
        "title": cloned["title"],
        "clone_of": created.json()["id"],
    }
    recreated = await client.post("/api/v1/tests", json=again)
    assert recreated.status_code == HTTPStatus.CREATED, recreated.text
    assert (recreated.json()["dev"], recreated.json()["dev_threads"]) == (
        created.json()["dev"],
        2,
    )


async def test_an_engines_spsa_defaults_give_its_one_configuration_under_dev(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    client = instance.client

    refused = await client.put("/api/v1/engines/stub/defaults/spsa", json={"base": {"hash": 64}})
    sprt = await client.put("/api/v1/engines/stub/defaults/sprt", json={"base": {"hash": 64}})

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
    assert [e["loc"] for e in refused.json()["errors"]] == [["body", "base"]]
    assert sprt.status_code == HTTPStatus.OK, sprt.text


async def test_a_network_the_configurations_profile_leaves_unused_stays_out_of_its_clone(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    """The one configuration's Build profile bundles its own network, so the Network
    Override goes unused on both sides, and its clone doesn't bring it back."""
    await instance.register_stub_engine(stub_engine)
    client = instance.client
    weights = b"tuned weights"
    uploaded = await upload(client, weights)
    assert uploaded.status_code == HTTPStatus.CREATED, uploaded.text
    bundled = await client.post(
        "/api/v1/engines/stub/profiles", json={"name": "bundled", "network_make_variable": None}
    )
    assert bundled.status_code == HTTPStatus.CREATED, bundled.text
    body = spsa_draft(
        parameters=[FUTILITY], profile="bundled", network=hashlib.sha256(weights).hexdigest()
    )

    preview = await client.post("/api/v1/tests/preview", json=body)
    created = await client.post("/api/v1/tests", json=body)

    assert preview.status_code == HTTPStatus.OK, preview.text
    assert [(n["loc"], n["msg"]) for n in preview.json()["notices"]] == [
        (
            ["settings", "network"],
            "The Build profile bundled sets no network make variable, "
            "so the test builds without a Network.",
        )
    ]
    assert created.status_code == HTTPStatus.CREATED, created.text
    test = created.json()
    assert (test["dev_network"], test["base_network"]) == (None, None)
    clone = await client.get(f"/api/v1/tests/{test['id']}/clone")
    assert clone.status_code == HTTPStatus.OK, clone.text
    assert clone.json()["overrides"] == {"parameters": [FUTILITY], "profile": "bundled"}
