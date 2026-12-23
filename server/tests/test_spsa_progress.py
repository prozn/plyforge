"""An SPSA test's live progress, as a member following its page reads it.

The test view carries the Iterations played and each parameter's current value and
magnitude; the history carries every sample of θ, stamped with its Iteration; and the
test's event stream carries the samples each report adds. Workers are bare protocol
clients reporting whole Perturbations, as in `test_spsa_perturbations.py`.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from test_spsa_perturbations import THREADS, parameter_settings, played, report_of, signs_of

from conftest import raw_worker, setup_test, spsa_draft
from plyforge import spsa

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import Instance

# Depth's magnitude stays under the integer floor of 0.5 for the whole run.
PARAMETERS = (
    spsa.Parameter("Aggression", spsa.ParameterKind.INT, 100, 0, 200, c_end=10, r_end=0.002),
    spsa.Parameter("Scale", spsa.ParameterKind.FLOAT, 1.0, 0.5, 1.5, c_end=0.05, r_end=0.002),
    spsa.Parameter("Depth", spsa.ParameterKind.INT, 6, 1, 12, c_end=0.2, r_end=0.002),
)
STARTS = [100.0, 1.0, 6.0]


async def start_test(
    instance: Instance, stub_engine: StubEngineRepo, iterations: int, **settings: object
) -> tuple[int, str]:
    """An SPSA test of PARAMETERS over `iterations`, with `settings` overriding the
    instance's SPSA defaults, and a worker token; returns the test's ID and the token.
    Each Perturbation is four pairs unless `settings` say otherwise."""
    await instance.register_stub_engine(stub_engine)
    settings = {"pairs_per_perturbation": 4, **settings}
    body = spsa_draft(parameters=parameter_settings(PARAMETERS), iterations=iterations, **settings)
    created = await instance.client.post("/api/v1/tests", json=body)
    assert created.status_code == HTTPStatus.CREATED, created.text
    token = (await instance.new_worker_token())["token"]
    return created.json()["id"], token


async def get_test(instance: Instance, test_id: int) -> dict:
    return (await instance.client.get(f"/api/v1/tests/{test_id}")).json()


def progress_of(test: dict) -> tuple[int, list[tuple[str, object, object]]]:
    """The test's Iterations and each parameter's name, current value and current c."""
    progress = test["spsa_progress"]
    return progress["iterations"], [(p["name"], p["value"], p["c"]) for p in progress["parameters"]]


async def test_a_new_spsa_test_shows_no_iterations_with_each_parameter_at_its_start(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await start_test(instance, stub_engine, iterations=1000)

    test = await get_test(instance, test_id)

    assert test["spsa_progress"]["samples"] == 0
    # c_1 = c_end · 1000^0.101; Depth's 0.40 is raised to the integer floor.
    assert progress_of(test) == (
        0,
        [
            ("Aggression", 100.0, pytest.approx(20.09, abs=0.01)),
            ("Scale", 1.0, pytest.approx(0.1005, abs=1e-4)),
            ("Depth", 6.0, 0.5),
        ],
    )


async def test_a_fixed_games_test_has_no_spsa_progress(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)

    assert (await get_test(instance, test_id))["spsa_progress"] is None


async def test_an_accepted_perturbation_moves_the_iterations_values_and_magnitudes_on(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await start_test(instance, stub_engine, iterations=1000)
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbation"]
        await worker.report(batch["id"], **report_of((first, played(first, won_pairs=3))))

    test = await get_test(instance, test_id)
    theta = schedule.update(STARTS, k=1, signs=signs_of(first, PARAMETERS), wins=6, losses=0)
    # The next Perturbation goes out at k = 5.
    magnitudes = [coefficients.c for coefficients in schedule.coefficients(5)]
    assert progress_of(test) == (
        4,
        [
            (p.name, pytest.approx(value), pytest.approx(c))
            for p, value, c in zip(PARAMETERS, theta, magnitudes, strict=True)
        ],
    )


async def test_with_gamma_0_each_magnitude_stays_at_c_end_or_the_integer_floor(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await start_test(instance, stub_engine, iterations=1000, spsa_gamma=0)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbation"]
        reply = await worker.report(batch["id"], **report_of((first, played(first))))
        second = reply.json()["perturbation"]
        await worker.report(
            batch["id"], **report_of((first, played(first)), (second, played(second)))
        )

    iterations, parameters = progress_of(await get_test(instance, test_id))
    assert (iterations, [(name, c) for name, _, c in parameters]) == (
        8,
        [("Aggression", 10.0), ("Scale", 0.05), ("Depth", 0.5)],
    )
    # The history is stamped with Iterations and games, not derived from c_k, so a
    # schedule whose c_k never changes still charts each sample where it was played.
    history = (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json()
    assert [(s["iteration"], s["games"]) for s in history["samples"]] == [(4, 8), (8, 16)]


async def test_a_finished_test_shows_the_magnitudes_of_its_last_iteration(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await start_test(instance, stub_engine, iterations=4, pairs_per_perturbation=4)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        only = batch["perturbation"]
        await worker.report(batch["id"], **report_of((only, played(only))))

    test = await get_test(instance, test_id)
    assert test["state"] == "finished"
    # At the last Iteration, c_k is c_end: k^gamma cancels N^gamma.
    assert progress_of(test) == (
        4,
        [
            ("Aggression", 100.0, pytest.approx(10.0)),
            ("Scale", 1.0, pytest.approx(0.05)),
            ("Depth", 6.0, 0.5),
        ],
    )


async def test_the_history_holds_a_sample_of_theta_for_each_accepted_perturbation(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await start_test(instance, stub_engine, iterations=1000)
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbation"]
        won = played(first, won_pairs=1)
        reply = await worker.report(batch["id"], **report_of((first, won)))
        second = reply.json()["perturbation"]
        lost = played(second, lost_pairs=2)
        instance.clock.advance(timedelta(minutes=1))
        await worker.report(batch["id"], **report_of((first, won), (second, lost)))

    history = (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json()
    # The test counts its samples, so a page can tell when its copy of them has a gap.
    assert (await get_test(instance, test_id))["spsa_progress"]["samples"] == len(
        history["samples"]
    )
    after_first = schedule.update(STARTS, k=1, signs=signs_of(first, PARAMETERS), wins=2, losses=0)
    after_second = schedule.update(
        after_first, k=5, signs=signs_of(second, PARAMETERS), wins=0, losses=4
    )
    assert history["samples"] == [
        {
            "iteration": 4,
            "games": 8,
            "at": "2026-01-01T12:00:00Z",
            "values": pytest.approx(list(after_first)),
        },
        {
            "iteration": 8,
            "games": 16,
            "at": "2026-01-01T12:01:00Z",
            "values": pytest.approx(list(after_second)),
        },
    ]


async def test_a_fixed_games_tests_history_has_no_samples(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, _ = await setup_test(instance, stub_engine, games=200)

    history = (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json()

    assert history == {"points": [], "samples": []}


async def test_each_event_carries_the_samples_of_the_latest_accepted_report(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    test_id, token = await start_test(instance, stub_engine, iterations=1000)

    async with (
        instance.events(f"/api/v1/tests/{test_id}/events") as stream,
        raw_worker(instance, token, threads=THREADS) as worker,
    ):
        batch = await worker.request_batch()
        assert batch is not None
        leased = await stream.next_event()
        await stream.next_event()  # the bench
        first = batch["perturbation"]
        results = [(first, played(first))]
        reply = await worker.report(batch["id"], **report_of(*results))
        one = await stream.next_event()
        await worker.report(batch["id"], **report_of(*results))  # a replay
        replayed = await stream.next_event()
        second = reply.json()["perturbation"]
        results.append((second, played(second)))
        instance.clock.advance(timedelta(minutes=1))
        await worker.report(batch["id"], **report_of(*results))
        two = await stream.next_event()

    samples = (await instance.client.get(f"/api/v1/tests/{test_id}/history")).json()["samples"]
    assert [s["iteration"] for s in samples] == [4, 8]
    assert leased["samples"] == []
    assert one["samples"] == replayed["samples"] == samples[:1]
    assert two["samples"] == samples[1:]
    test = await get_test(instance, test_id)
    assert (two["test"], test["spsa_progress"]["iterations"]) == (test, 8)


async def test_an_spsa_tests_eta_is_its_iterations_left_at_the_pace_of_its_workers(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    # 1000 Iterations at 10+0.1, which takes about 64 seconds a pair at full clock use.
    test_id, token = await start_test(instance, stub_engine, iterations=1000)
    queued = await get_test(instance, test_id)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        leased = await get_test(instance, test_id)
        first = batch["perturbation"]
        instance.clock.advance(timedelta(seconds=160))
        await worker.report(batch["id"], **report_of((first, played(first))))
        reported = await get_test(instance, test_id)

    assert queued["eta_seconds"] is None
    # One Lane at the nominal pace: 1000 Iterations at 1/64 of a pair a second.
    assert leased["eta_seconds"] == pytest.approx(64_000)
    # 996 Iterations left at (4 + 1) pairs over (160 + 64) seconds.
    assert reported["eta_seconds"] == pytest.approx(44_620.8)
