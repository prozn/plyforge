"""Members configure and create SPSA tests through the defaults stack.

SPSA tests resolve like any test: the instance's SPSA defaults, then each side's
Engine's, then a Preset, then the Overrides. The tuned parameters come from an Engine,
a Preset or the Overrides, never from the instance. Creation fixes the schedule's
constants and starts θ at each parameter's start.

The worked example from `test_spsa.py`: 100 Iterations, alpha = gamma = 0.5 and A-ratio 0.21
give A = 21, and a parameter with c_end = 2 and r_end = 0.25 then has c = 2 · √100 = 20
and a = 0.25 · 2² · √121 = 11.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from test_spsa_perturbations import progress

from conftest import edit_instance_defaults, spsa_draft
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


@pytest.mark.parametrize(
    ("parameters", "loc", "message"),
    [
        pytest.param([{**FUTILITY, "name": "threads"}], [0, "name"], "worker", id="threads"),
        pytest.param([{**FUTILITY, "name": "HASH"}], [0, "name"], "worker", id="hash"),
        pytest.param([FUTILITY, {**DEPTH, "name": "futility"}], [], "twice", id="twice"),
        pytest.param([{**FUTILITY, "name": "Move Overhead"}], [0, "name"], "pattern", id="space"),
        pytest.param([{**FUTILITY, "start": 101}], [0], "within the bounds", id="start"),
        pytest.param([{**FUTILITY, "min": 100, "max": 0}], [0], "below", id="bounds"),
        pytest.param([{**FUTILITY, "c_end": 0}], [0], "positive", id="c-end"),
        pytest.param([{**DEPTH, "max": 12.5}], [0], "whole", id="fractional"),
        pytest.param([], [], "at least 1", id="none"),
        pytest.param([{**FUTILITY, "name": "Tune,Factor"}], [0, "name"], "pattern", id="comma"),
        # c_end² overflows a float, and a tiny c_end's square vanishes to zero.
        pytest.param([{**FUTILITY, "c_end": 1e200}], [0], "compute", id="huge-c-end"),
        pytest.param([{**FUTILITY, "c_end": 1e-200}], [0], "compute", id="tiny-c-end"),
    ],
)
async def test_creation_refuses_parameters_with_no_sensible_schedule(
    instance: Instance,
    stub_engine: StubEngineRepo,
    parameters: list[dict[str, object]],
    loc: list[str | int],
    message: str,
) -> None:
    await instance.register_stub_engine(stub_engine)

    created = await instance.client.post("/api/v1/tests", json=spsa_draft(parameters=parameters))

    assert created.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    [error] = created.json()["errors"]
    assert error["loc"] == ["body", "overrides", "parameters", *loc]
    assert message in error["msg"]


@pytest.mark.parametrize(
    ("setting", "value", "message"),
    [
        pytest.param("iterations", 0, "Iteration", id="no-iterations"),
        pytest.param("spsa_alpha", -0.1, "negative", id="alpha"),
        pytest.param("spsa_gamma", -0.1, "negative", id="gamma"),
        pytest.param("a_ratio", -0.1, "negative", id="a-ratio"),
        pytest.param("pairs_per_perturbation", 0, "greater than or equal to 1", id="pairs"),
    ],
)
async def test_creation_refuses_schedule_settings_with_no_sensible_schedule(
    instance: Instance, stub_engine: StubEngineRepo, setting: str, value: float, message: str
) -> None:
    await instance.register_stub_engine(stub_engine)

    created = await instance.client.post(
        "/api/v1/tests", json=spsa_draft(parameters=[FUTILITY], **{setting: value})
    )

    assert created.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    [error] = created.json()["errors"]
    assert error["loc"] == ["body", "overrides", setting]
    assert message in error["msg"]


async def test_gamma_zero_keeps_the_magnitude_at_c_end(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    created = await instance.client.post(
        "/api/v1/tests",
        json=spsa_draft(parameters=[FUTILITY], **{**WORKED, "spsa_gamma": 0}),
    )

    assert created.status_code == HTTPStatus.CREATED, created.text
    [parameter] = created.json()["spsa"]["parameters"]
    assert parameter["c"] == pytest.approx(FUTILITY["c_end"])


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


@pytest.mark.parametrize("path", ["/api/v1/tests/preview", "/api/v1/tests"])
async def test_preview_and_creation_refuse_a_schedule_too_large_to_compute(
    instance: Instance, stub_engine: StubEngineRepo, path: str
) -> None:
    await instance.register_stub_engine(stub_engine)
    # 100^200 is beyond a float, though gamma = 200 alone gives a schedule over one Iteration.
    body = spsa_draft(parameters=[FUTILITY], iterations=ITERATIONS, spsa_gamma=200)

    refused = await instance.client.post(path, json=body)

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
    [error] = refused.json()["errors"]
    assert error["loc"] == ["settings", "spsa_gamma"]
    assert "too large" in error["msg"]
