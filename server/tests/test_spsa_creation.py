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
from sqlalchemy import update
from stub_engine import StubEngineRepo
from test_networks import upload as upload_network
from test_spsa_perturbations import progress

from conftest import edit_instance_defaults, raw_worker, spsa_draft
from plyforge import models, spsa

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncConnection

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
    assert "games" not in body["settings"]
    assert "dev" not in body["settings"]
    assert "base" not in body["settings"]
    assert body["settings"]["ref"] == "patch"
    assert body["settings"]["threads"] == 1
    assert body["sources"]["threads"] == "instance"
    assert body["sources"]["profile"] == "engine"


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
    assert body["engine"] == "stub"
    assert body["ref"] == "patch"
    assert body["bench"] is None
    assert "dev" not in body
    assert "base" not in body
    assert body["overrides"] == {"iterations": ITERATIONS}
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
    draft = spsa_draft(parameters=[FUTILITY], options='" fUtility "=10')
    for endpoint in ("/api/v1/tests/preview", "/api/v1/tests"):
        refused = await instance.client.post(endpoint, json=draft)
        assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
        assert refused.json()["errors"][0]["loc"] == ["settings", "options"]
        assert "tuned parameter" in refused.json()["errors"][0]["msg"]


async def test_an_spsa_test_pins_one_revision_and_copies_the_configuration_to_both_sides(
    instance: Instance, stub_engine: StubEngineRepo, tmp_path: Path
) -> None:
    await instance.register_stub_engine(stub_engine)
    await instance.client.post("/api/v1/engines/stub/profiles", json={"name": "tune"})
    net_res = await upload_network(instance.client, b"spsa weights", engine="stub", name="nn-spsa")
    assert net_res.status_code == HTTPStatus.CREATED, net_res.text
    net_sha = net_res.json()["sha256"]

    bob = await instance.join("bob")
    fork = StubEngineRepo.create(tmp_path / "hosts" / "bob-fork.git")
    fork_sha = fork.commit(bench=2222222, message="Bob's tune", branch="tune-idea")
    await bob.put("/api/v1/engines/stub/fork", json={"url": fork.url})

    created = await bob.post(
        "/api/v1/tests",
        json=spsa_draft(
            ref="tune-idea",
            bench=3333333,
            profile="tune",
            network=net_sha,
            threads=4,
            hash=64,
            options="Contempt=5",
            parameters=[FUTILITY],
        ),
    )

    assert created.status_code == HTTPStatus.CREATED, created.text
    test = created.json()
    assert test["engine"] == test["base_engine"] == "stub"
    assert (
        test["dev"]
        == test["base"]
        == {
            "ref": "tune-idea",
            "sha": fork_sha,
            "bench": 3333333,
            "bench_typed": True,
        }
    )
    assert (test["dev_profile"], test["base_profile"]) == ("tune", "tune")
    assert test["dev_network"] == test["base_network"] == {"sha256": net_sha, "name": "nn-spsa"}
    assert (test["dev_threads"], test["base_threads"]) == (4, 4)
    assert (test["dev_hash"], test["base_hash"]) == (64, 64)
    assert (test["dev_options"], test["base_options"]) == ("Contempt=5", "Contempt=5")
    assert "base.ref" not in test["sources"]
    for key in ("profile", "network", "threads", "hash", "options"):
        assert test["sources"][key] == "override"
        assert f"dev.{key}" not in test["sources"]
        assert f"base.{key}" not in test["sources"]
    assert test["overrides"] == {
        "profile": "tune",
        "network": net_sha,
        "threads": 4,
        "hash": 64,
        "options": "Contempt=5",
        "parameters": [FUTILITY],
    }

    token = (await instance.new_worker_token())["token"]
    async with raw_worker(instance, token, threads=4) as worker:
        batch = await worker.request_batch(bench=False)
    assert batch is not None
    assert (batch["dev"]["repo_url"], batch["base"]["repo_url"]) == (fork.url, fork.url)
    assert (batch["dev"]["sha"], batch["base"]["sha"]) == (fork_sha, fork_sha)


@pytest.mark.parametrize(
    ("payload", "expected_locs"),
    [
        # Stands for top-level two-side / extra-base rejections on `SpsaTestDraft`/`SpsaTestCreate`.
        pytest.param(
            {
                "type": "spsa",
                "dev": {"engine": "stub", "ref": "patch"},
                "base": {"engine": "stub", "ref": "main"},
                "overrides": {"parameters": [FUTILITY]},
            },
            {("body", "engine"), ("body", "dev"), ("body", "base")},
            id="two-sides",
        ),
        # Stands for `SharedSettings` `extra="forbid"` rejecting side-specific overrides
        # (`dev` or `base`).
        pytest.param(
            spsa_draft(
                parameters=[FUTILITY], overrides={"dev": {"threads": 2}, "parameters": [FUTILITY]}
            ),
            {("body", "overrides", "dev")},
            id="side-overrides",
        ),
    ],
)
async def test_spsa_preview_and_create_reject_two_configurations_or_side_settings(
    instance: Instance,
    payload: dict[str, object],
    expected_locs: set[tuple[str | int, ...]],
) -> None:
    """Reject two-configuration and side-specific SPSA payloads before looking up any Engine."""
    await instance.create_first_admin()  # refused before any Engine is looked up
    for endpoint in ("/api/v1/tests/preview", "/api/v1/tests"):
        refused = await instance.client.post(endpoint, json=payload)
        assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
        locs = {tuple(error["loc"]) for error in refused.json()["errors"]}
        assert expected_locs <= locs


async def test_spsa_preview_works_without_ref_and_create_requires_ref_and_bench(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    no_ref = {"type": "spsa", "engine": "stub", "overrides": {"parameters": [FUTILITY]}}

    preview = await instance.client.post("/api/v1/tests/preview", json=no_ref)
    created = await instance.client.post("/api/v1/tests", json=no_ref)

    assert preview.status_code == HTTPStatus.OK, preview.text
    assert preview.json()["settings"]["ref"] is None
    assert created.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in created.json()["errors"]] == [["body", "ref"]]

    stub_engine.commit(bench=111, message="No bench", branch="nobench", bench_line=False)
    missing_bench = await instance.client.post(
        "/api/v1/tests", json=spsa_draft(ref="nobench", parameters=[FUTILITY])
    )
    assert missing_bench.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in missing_bench.json()["errors"]] == [["body", "bench"]]


async def test_spsa_engine_defaults_use_one_shared_configuration(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await instance.client.post("/api/v1/engines/stub/profiles", json={"name": "tune"})
    client = instance.client

    saved = await client.put(
        "/api/v1/engines/stub/defaults/spsa",
        json={
            "profile": "tune",
            "threads": 4,
            "hash": 64,
            "options": "Contempt=5",
            "parameters": [FUTILITY],
        },
    )
    assert saved.status_code == HTTPStatus.OK, saved.text
    preview = await client.post("/api/v1/tests/preview", json=spsa_draft())
    assert preview.status_code == HTTPStatus.OK, preview.text
    settings = preview.json()["settings"]
    assert (settings["profile"], settings["threads"], settings["hash"], settings["options"]) == (
        "tune",
        4,
        64,
        "Contempt=5",
    )

    sided_on_spsa = await client.put(
        "/api/v1/engines/stub/defaults/spsa", json={"dev": {"threads": 2}}
    )
    assert sided_on_spsa.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in sided_on_spsa.json()["errors"]] == [["body", "dev"]]

    flat_on_sprt = await client.put("/api/v1/engines/stub/defaults/sprt", json={"threads": 2})
    assert flat_on_sprt.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert [e["loc"] for e in flat_on_sprt.json()["errors"]] == [["body", "threads"]]


async def test_a_networkless_profile_in_spsa_emits_one_notice_and_drops_network_override(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    await instance.client.post(
        "/api/v1/engines/stub/profiles",
        json={"name": "bundled", "network_make_variable": None},
    )
    net_res = await upload_network(instance.client, b"spsa weights", engine="stub", name="nn-spsa")
    net_sha = net_res.json()["sha256"]
    draft = spsa_draft(profile="bundled", network=net_sha, parameters=[FUTILITY])

    preview = await instance.client.post("/api/v1/tests/preview", json=draft)
    assert preview.status_code == HTTPStatus.OK, preview.text
    assert preview.json()["settings"]["network"] is None
    assert [n["loc"] for n in preview.json()["notices"]] == [["settings", "network"]]

    created = await instance.client.post("/api/v1/tests", json=draft)
    assert created.status_code == HTTPStatus.CREATED, created.text
    assert created.json()["dev_network"] is None
    assert created.json()["base_network"] is None
    assert "network" not in created.json()["overrides"]


TYPED_BENCH = 1234
CLONE_THREADS = 2


async def test_an_spsa_clone_round_trips_through_the_single_configuration_api(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    client = instance.client
    await client.post("/api/v1/engines/stub/profiles", json={"name": "tune"})
    preset = await client.post(
        "/api/v1/engines/stub/presets",
        json={"name": "TunePreset", "settings": {"tc": "30+0.3", "threads": CLONE_THREADS}},
    )
    assert preset.status_code == HTTPStatus.CREATED, preset.text
    created = await client.post(
        "/api/v1/tests",
        json=spsa_draft(
            bench=TYPED_BENCH,
            preset="TunePreset",
            profile="tune",
            options="Contempt=5",
            iterations=ITERATIONS,
            parameters=[FUTILITY],
        ),
    )
    assert created.status_code == HTTPStatus.CREATED, created.text
    test = created.json()

    clone = await client.get(f"/api/v1/tests/{test['id']}/clone")
    assert clone.status_code == HTTPStatus.OK, clone.text
    body = clone.json()
    assert body["type"] == "spsa"
    assert body["engine"] == "stub"
    assert body["ref"] == "patch"
    assert body["bench"] == TYPED_BENCH
    assert body["preset"] == "TunePreset"
    assert body["overrides"] == {
        "profile": "tune",
        "options": "Contempt=5",
        "iterations": ITERATIONS,
        "parameters": [FUTILITY],
    }
    assert body["original"]["profile"] == "tune"
    assert body["original"]["threads"] == CLONE_THREADS
    assert body["original"]["options"] == "Contempt=5"
    assert body["original"]["reference_nps"] == test["reference_nps"]
    assert "base.ref" not in body["original"]
    assert "dev.threads" not in body["original"]
    assert body["changed"] == []

    # Round-trip preview & create directly from the clone payload.
    round_trip = {
        "type": body["type"],
        "engine": body["engine"],
        "ref": body["ref"],
        "bench": body["bench"],
        "preset": body["preset"],
        "overrides": body["overrides"],
        "title": body["title"],
        "description": body["description"],
        "clone_of": test["id"],
    }
    preview = await client.post(
        "/api/v1/tests/preview",
        json={k: v for k, v in round_trip.items() if k not in {"title", "description"}},
    )
    assert preview.status_code == HTTPStatus.OK, preview.text
    recreated = await client.post("/api/v1/tests", json=round_trip)
    assert recreated.status_code == HTTPStatus.CREATED, recreated.text
    recreated_test = recreated.json()
    assert recreated_test["dev"] == recreated_test["base"]
    assert (recreated_test["dev_profile"], recreated_test["base_profile"]) == ("tune", "tune")
    assert (recreated_test["dev_threads"], recreated_test["base_threads"]) == (
        CLONE_THREADS,
        CLONE_THREADS,
    )
    assert (recreated_test["dev_options"], recreated_test["base_options"]) == (
        "Contempt=5",
        "Contempt=5",
    )

    # Moving the branch drops the typed bench on a subsequent clone, and changing
    # reference_nps flags reference_nps.
    stub_engine.commit(bench=999, message="Moved", branch="patch")
    await client.patch("/api/v1/engines/stub", json={"reference_nps": test["reference_nps"] * 2})
    moved_clone = (await client.get(f"/api/v1/tests/{test['id']}/clone")).json()
    assert moved_clone["bench"] is None
    assert "reference_nps" in moved_clone["changed"]


async def test_legacy_sided_spsa_overrides_still_list_and_refuse_clone_cleanly(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    """Pre-existing SPSA rows with old dev/base overrides must not crash test listing."""
    await instance.register_stub_engine(stub_engine)
    client = instance.client
    created = await client.post("/api/v1/tests", json=spsa_draft(parameters=[FUTILITY]))
    assert created.status_code == HTTPStatus.CREATED, created.text
    test_id = created.json()["id"]

    legacy = {"dev": {"profile": "tune"}, "base": {"profile": "tune"}, "parameters": [FUTILITY]}
    await connection.execute(
        update(models.Test).where(models.Test.id == test_id).values(overrides=legacy)
    )

    listed = await client.get("/api/v1/tests")
    assert listed.status_code == HTTPStatus.OK, listed.text
    assert listed.json()["items"][0]["overrides"] == legacy

    fetched = await client.get(f"/api/v1/tests/{test_id}")
    assert fetched.status_code == HTTPStatus.OK, fetched.text

    cloned = await client.get(f"/api/v1/tests/{test_id}/clone")
    assert cloned.status_code == HTTPStatus.CONFLICT, cloned.text
    assert cloned.json()["type"] == "clone-unsupported"
