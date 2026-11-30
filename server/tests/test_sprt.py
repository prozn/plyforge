"""SPRT tests: created with their hypotheses, played until the LLR crosses a bound."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from conftest import drawn_pairs, raw_worker

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartWorker

# The most Batches a worker plays before a scenario gives up on a verdict.
MAX_BATCHES = 10


def sprt_test(
    sprt: dict[str, object] | None, games: int | None = None, type_: str = "sprt"
) -> dict[str, object]:
    """The body creating an SPRT test of the stub engine's `patch` against `main`."""
    return {
        "type": type_,
        "engine": "stub",
        "dev_ref": "patch",
        "base_ref": "main",
        "tc": "10+0.1",
        "games": games,
        "sprt": sprt,
    }


async def create_sprt_test(
    instance: Instance,
    stub_engine: StubEngineRepo,
    sprt: dict[str, object],
    games: int | None = None,
) -> int:
    """Create an SPRT test of the stub engine's `patch` against `main`; returns its ID."""
    await instance.register_stub_engine(stub_engine)
    response = await instance.client.post("/api/v1/tests", json=sprt_test(sprt, games))
    assert response.status_code == HTTPStatus.CREATED, response.text
    return response.json()["id"]


async def play_until_idle(instance: Instance, start_worker: StartWorker) -> None:
    """Let one worker play Batches until the instance has no more work for it."""
    token = (await instance.new_worker_token())["token"]
    async with start_worker(token, threads=2) as worker:
        for _ in range(MAX_BATCHES):
            if await worker.work_once() is not None:
                return
    pytest.fail(f"the test was still handing out work after {MAX_BATCHES} Batches")


async def test_an_sprt_test_is_created_with_its_wald_bounds(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    response = await instance.client.post(
        "/api/v1/tests",
        json=sprt_test({"elo0": 0, "elo1": 2, "alpha": 0.05, "beta": 0.1}, games=20_000),
    )

    assert response.status_code == HTTPStatus.CREATED, response.text
    test = response.json()
    assert test["type"] == "sprt"
    assert test["verdict"] is None
    # Normalised Elo unless the form says otherwise; ln(beta/(1-alpha)), ln((1-beta)/alpha).
    assert test["sprt"] == {
        "elo0": 0,
        "elo1": 2,
        "model": "normalized",
        "alpha": 0.05,
        "beta": 0.1,
        "lower": pytest.approx(-2.251292),
        "upper": pytest.approx(2.890372),
    }


# Marked here, not by conftest: a parametrized test needs the anyio marker before
# collection ends, or its parameters are lost.
@pytest.mark.anyio
@pytest.mark.parametrize(
    ("type_", "sprt"),
    [
        pytest.param("sprt", None, id="sprt-without-hypotheses"),
        pytest.param("fixed_games", {"elo0": 0, "elo1": 2}, id="hypotheses-without-sprt"),
        pytest.param("sprt", {"elo0": 2, "elo1": 2}, id="elo1-not-above-elo0"),
        pytest.param("sprt", {"elo0": 0, "elo1": 2, "alpha": 0}, id="alpha-zero"),
        pytest.param("sprt", {"elo0": 0, "elo1": 2, "beta": 0.5}, id="beta-a-coin-toss"),
        pytest.param("sprt", {"elo0": 0, "elo1": 500}, id="elo1-out-of-range"),
        pytest.param("sprt", {"elo0": 0, "elo1": 1e-14}, id="bounds-too-close"),
        pytest.param("sprt", {"elo0": 0, "elo1": 2, "alpha": 1e-320}, id="alpha-vanishing"),
        pytest.param("sprt", {"elo0": 0, "elo1": 2, "model": "bayes"}, id="unknown-model"),
        pytest.param("fixed_games", None, id="fixed-games-without-games"),
    ],
)
async def test_an_sprt_test_needs_sound_hypotheses(
    instance: Instance, stub_engine: StubEngineRepo, type_: str, sprt: dict | None
) -> None:
    await instance.register_stub_engine(stub_engine)

    response = await instance.client.post("/api/v1/tests", json=sprt_test(sprt, type_=type_))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["type"] == "validation-error"


async def test_an_sprt_test_may_have_no_maximum(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await create_sprt_test(instance, stub_engine, {"elo0": 0, "elo1": 2})
    token = (await instance.new_worker_token())["token"]

    async with raw_worker(instance, token, threads=4) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        reply = await worker.report(batch["id"], **drawn_pairs("0-9", 10))

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["games"] is None
    assert reply.json()["action"] == "continue"
    assert test["state"] == "running"
    # All draws: the LLR doesn't move, so it would take a long time to decide.
    assert test["stats"]["sprt"]["eta"]["remaining_pairs"] > 0


async def test_a_rejected_sprt_says_what_is_wrong(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)

    response = await instance.client.post("/api/v1/tests", json=sprt_test({"elo0": 2, "elo1": 2}))

    assert response.json()["errors"] == [
        {
            "loc": ["body", "sprt"],
            "msg": "Elo1 must be at least 0.01 greater than Elo0.",
            "type": "value_error",
        }
    ]


async def test_a_recorded_stream_drives_an_sprt_test_to_pass(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    # The recording has Dev about 160 nElo ahead, far clear of H0: nElo = 0.
    test_id = await create_sprt_test(instance, stub_engine, {"elo0": 0, "elo1": 20}, games=1000)

    await play_until_idle(instance, start_worker)

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    history = (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json()
    assert test["state"] == "finished"
    assert test["verdict"] == "passed"
    assert test["finished_at"] is not None
    sprt = test["stats"]["sprt"]
    assert sprt["llr"] >= test["sprt"]["upper"]
    assert sprt["eta"] is None
    assert sprt["elo_low"] < sprt["elo"] < sprt["elo_high"]
    # It stopped as soon as the LLR crossed, short of its maximum.
    assert test["stats"]["pairs"] < test["games"] // 2
    llrs = [point["llr"] for point in history["points"]]
    assert llrs[-1] == pytest.approx(sprt["llr"])
    assert all(llr < test["sprt"]["upper"] for llr in llrs[:-1])
    # The chart ends where the stats block is: the median-unbiased Elo and interval.
    assert history["points"][-1]["sprt_elo"] == {
        "value": pytest.approx(sprt["elo"]),
        "low": pytest.approx(sprt["elo_low"]),
        "high": pytest.approx(sprt["elo_high"]),
    }


async def test_a_recorded_stream_drives_an_sprt_test_to_fail(
    instance: Instance, stub_engine: StubEngineRepo, start_worker: StartWorker
) -> None:
    # Dev's lead in the recording, about 90 Elo, falls well short of H0: Elo = 150.
    test_id = await create_sprt_test(
        instance, stub_engine, {"elo0": 150, "elo1": 200, "model": "logistic"}, games=1000
    )

    await play_until_idle(instance, start_worker)

    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert test["verdict"] == "failed"
    assert test["stats"]["sprt"]["llr"] <= test["sprt"]["lower"]
    assert test["stats"]["pairs"] < test["games"] // 2


async def test_late_reports_after_the_verdict_leave_it_and_its_results_alone(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id = await create_sprt_test(instance, stub_engine, {"elo0": 0, "elo1": 100})
    token = (await instance.new_worker_token())["token"]

    async with (
        raw_worker(instance, token, threads=4) as first,
        raw_worker(instance, token, threads=4) as second,
    ):
        early, late = await first.request_batch(), await second.request_batch()
        assert early is not None
        assert late is not None
        # Twenty pairs, half of them Dev winning both games: enough to pass.
        winning = {
            "finished": "0-19",
            "pentanomial": [0, 0, 10, 0, 10],
            "wins": 20,
            "losses": 0,
            "draws": 20,
            "endings": {"normal": 40},
        }
        crossing = await first.report(early["id"], **winning)
        decided = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
        history = (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json()
        start = late["pair_start"]
        late_pairs = drawn_pairs(f"{start}-{start + 19}", 20)
        stopped = await second.report(late["id"], **late_pairs)
        replayed = await second.report(late["id"], **late_pairs)
        recounted = await second.report(
            late["id"], **{**late_pairs, "pentanomial": [10, 0, 0, 0, 10]}
        )
        offered = await first.request_batch()

    assert crossing.json()["action"] == "stop"
    assert decided["verdict"] == "passed"
    assert stopped.status_code == HTTPStatus.OK
    assert stopped.json()["action"] == "stop"
    # The late pairs were stored: the same report again is a replay, a different
    # count of the same pairs a contradiction.
    assert replayed.json()["action"] == "stop"
    assert recounted.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert offered is None
    after = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert after == decided
    assert after["results"]["pentanomial"] == [0, 0, 10, 0, 10]
    assert (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json() == history
