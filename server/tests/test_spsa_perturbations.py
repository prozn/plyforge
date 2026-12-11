"""SPSA Perturbations: leased with Batches, checked and applied as each one finishes.

Each worker here is a bare protocol client, as in `test_batch_leases.py`, so a test
decides exactly what a worker reports and when it goes quiet. Each test is created as
a member creates one, through the API.
"""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, TypedDict

import pytest

from conftest import raw_worker, setup_test, spsa_draft
from plyforge import spsa, tuning
from plyforge.db import Database

if TYPE_CHECKING:
    from collections.abc import Iterable

    import httpx2
    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance, StartInstance

LEASE = timedelta(minutes=5)
THREADS = 2
PARAMETERS = (
    spsa.Parameter("Aggression", spsa.ParameterKind.INT, 100, 0, 200, c_end=10, r_end=0.002),
    spsa.Parameter("Scale", spsa.ParameterKind.FLOAT, 1.0, 0.5, 1.5, c_end=0.05, r_end=0.002),
)


def parameter_settings(parameters: Iterable[spsa.Parameter]) -> list[dict[str, object]]:
    """Parameters as a draft gives them."""
    return [
        {
            "name": p.name,
            "kind": p.kind.value,
            "start": p.start,
            "min": p.minimum,
            "max": p.maximum,
            "c_end": p.c_end,
            "r_end": p.r_end,
        }
        for p in parameters
    ]


async def create_spsa_test(
    client: httpx2.AsyncClient, iterations: int, pairs_per_perturbation: int | None = None
) -> int:
    """Create an SPSA test of PARAMETERS on the stub engine, `patch` against `main`,
    over `iterations`, with the instance's other SPSA defaults, as `client`'s account;
    returns its ID."""
    body = spsa_draft(
        parameters=parameter_settings(PARAMETERS),
        iterations=iterations,
        pairs_per_perturbation=pairs_per_perturbation,
    )
    created = await client.post("/api/v1/tests", json=body)
    assert created.status_code == HTTPStatus.CREATED, created.text
    return created.json()["id"]


async def start_spsa_test(
    instance: Instance,
    stub_engine: StubEngineRepo,
    iterations: int,
    pairs_per_perturbation: int | None = None,
) -> tuple[int, str]:
    """An SPSA test of PARAMETERS over `iterations` and a worker token; returns the
    test's ID and the token. Its Batches are 10+0.1, the instance's SPSA default."""
    await instance.register_stub_engine(stub_engine)
    test_id = await create_spsa_test(instance.client, iterations, pairs_per_perturbation)
    token = (await instance.new_worker_token())["token"]
    return test_id, token


async def progress(connection: AsyncConnection, test_id: int) -> tuning.Progress:
    async with Database(connection).session() as db:
        return await tuning.progress(db, test_id)


class Result(TypedDict):
    """A whole Perturbation's result, as a report lists it."""

    id: int
    signs: dict[str, int]
    pentanomial: list[int]
    wins: int
    losses: int
    draws: int


def parameter(perturbation: dict, name: str) -> dict:
    """The Perturbation's entry for the parameter `name`: its sign and both sides' values."""
    return next(p for p in perturbation["parameters"] if p["name"] == name)


def sign(value: object) -> spsa.Sign:
    if value == 1:
        return 1
    assert value == -1, f"{value} is not a sign"
    return -1


def signs_of(
    perturbation: dict, parameters: Iterable[spsa.Parameter] = PARAMETERS
) -> list[spsa.Sign]:
    """The Perturbation's signs, in the order of `parameters`."""
    return [sign(parameter(perturbation, p.name)["sign"]) for p in parameters]


def played(perturbation: dict, won_pairs: int = 0, lost_pairs: int = 0) -> Result:
    """The result of a whole Perturbation as issued: each pair won, lost or drawn by
    Dev outright, `won_pairs` won and `lost_pairs` lost and the rest drawn."""
    drawn_pairs = perturbation["pair_count"] - won_pairs - lost_pairs
    return {
        "id": perturbation["id"],
        "signs": {p["name"]: p["sign"] for p in perturbation["parameters"]},
        "pentanomial": [lost_pairs, 0, drawn_pairs, 0, won_pairs],
        "wins": 2 * won_pairs,
        "losses": 2 * lost_pairs,
        "draws": 2 * drawn_pairs,
    }


def pairs_of(perturbation: dict) -> range:
    start = perturbation["pair_start"]
    return range(start, start + perturbation["pair_count"])


def report_of(*results: tuple[dict, Result]) -> dict[str, object]:
    """A cumulative report of whole Perturbations, each with its result."""
    finished = sorted(n for perturbation, _ in results for n in pairs_of(perturbation))
    played_results = [result for _, result in results]
    return {
        "finished": ",".join(map(str, finished)),
        "pentanomial": [sum(r["pentanomial"][i] for r in played_results) for i in range(5)],
        "wins": sum(r["wins"] for r in played_results),
        "losses": sum(r["losses"] for r in played_results),
        "draws": sum(r["draws"] for r in played_results),
        "perturbations": played_results,
    }


async def test_a_batch_carries_perturbations_of_twice_its_concurrency_issued_at_k_1(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await start_spsa_test(instance, stub_engine, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()

    assert batch is not None
    perturbations = batch["perturbations"]
    # 14 pairs per slot fill 15 minutes at 10+0.1: 28 pairs, so seven Perturbations of 4.
    assert [(p["pair_start"], p["pair_count"]) for p in perturbations] == [
        (n, 4) for n in range(0, 28, 4)
    ]
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))
    (aggression, scale) = schedule.coefficients(1)
    for perturbation in perturbations:
        assert [p["name"] for p in perturbation["parameters"]] == ["Aggression", "Scale"]
        tuned, scaled = parameter(perturbation, "Aggression"), parameter(perturbation, "Scale")
        assert {tuned["sign"], scaled["sign"]} <= {1, -1}
        # Aggression is rounded with one draw shared by both sides, so they stay 2·c_k
        # apart give or take one; Scale is exactly 1.0 ± c_k, Dev taking the sign.
        assert isinstance(tuned["dev"], int)
        assert abs(tuned["dev"] - tuned["base"] - 2 * aggression.c * tuned["sign"]) <= 1
        assert scaled["dev"] == pytest.approx(1.0 + scale.c * scaled["sign"])
        assert scaled["base"] == pytest.approx(1.0 - scale.c * scaled["sign"])


async def test_a_set_pairs_per_perturbation_sizes_the_perturbations_and_a_gap_shortens_one(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await start_spsa_test(instance, stub_engine, iterations=30, pairs_per_perturbation=8)

    async with (
        raw_worker(instance, token, threads=THREADS) as first,
        raw_worker(instance, token, threads=THREADS) as second,
    ):
        whole = await first.request_batch()
        rest = await second.request_batch()

    assert whole is not None
    assert rest is not None
    # 28 pairs a Batch hold three whole Perturbations of 8; the last 6 of the 30
    # Iterations make one shortened Perturbation.
    assert [(p["pair_start"], p["pair_count"]) for p in whole["perturbations"]] == [
        (0, 8),
        (8, 8),
        (16, 8),
    ]
    assert [(p["pair_start"], p["pair_count"]) for p in rest["perturbations"]] == [(24, 6)]


async def test_a_finished_perturbation_is_applied_once_at_its_issued_k(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbations"][0]
        result = played(first, won_pairs=3)
        replies = [
            await worker.report(batch["id"], **report_of((first, result))),
            await worker.report(batch["id"], **report_of((first, result))),
        ]
        instance.clock.advance(timedelta(seconds=30))
        empty = await worker.report(batch["id"], **report_of())

    assert [r.status_code for r in replies] == [HTTPStatus.OK] * 2, replies[0].text
    assert empty.status_code == HTTPStatus.OK, empty.text
    state = await progress(connection, test_id)
    expected = schedule.update((100.0, 1.0), k=1, signs=signs_of(first), wins=6, losses=0)
    assert (state.iterations, len(state.samples)) == (4, 1)
    assert state.theta == pytest.approx(expected)
    assert [(s.iteration, s.games, s.theta) for s in state.samples] == [
        (4, 8, pytest.approx(expected))
    ]
    assert state.samples[0].at == instance.clock.now() - timedelta(seconds=30)


async def test_a_perturbation_reported_with_other_signs_is_refused_and_not_applied(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbations"][0]
        flipped = played(first, won_pairs=2)
        flipped["signs"] = {name: -sign for name, sign in flipped["signs"].items()}
        reply = await worker.report(batch["id"], **report_of((first, flipped)))

    assert reply.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, reply.text
    assert reply.json()["type"] == "report-invalid"
    state = await progress(connection, test_id)
    assert (state.theta, state.iterations, state.samples) == ((100.0, 1.0), 0, ())


async def test_reports_that_disagree_with_their_perturbations_are_refused(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first, second = batch["perturbations"][:2]
        accepted = await worker.report(
            batch["id"], **report_of((first, played(first, won_pairs=1)), (second, played(second)))
        )
        unknown = played(second)
        unknown["id"] = 0
        bad = {
            # Two pairs of the second Perturbation, played but not whole.
            "partial": {**report_of((first, played(first, won_pairs=1))), "finished": "0-5"},
            "rewritten": report_of((first, played(first, lost_pairs=1)), (second, played(second))),
            # Older than the last report, but not what it said about the first.
            "stale and rewritten": report_of((first, played(first, lost_pairs=1))),
            "listed twice": {
                **report_of((first, played(first, won_pairs=1))),
                "perturbations": [played(first, won_pairs=1)] * 2,
            },
            "totals": {**report_of((first, played(first, won_pairs=1))), "wins": 0, "draws": 8},
            "unlisted": {
                **report_of((first, played(first, won_pairs=1)), (second, played(second))),
                "perturbations": [played(first, won_pairs=1)],
            },
            "unknown": report_of((first, played(first, won_pairs=1)), (second, unknown)),
        }
        replies = {name: await worker.report(batch["id"], **body) for name, body in bad.items()}

    assert accepted.status_code == HTTPStatus.OK, accepted.text
    assert {name: r.json()["type"] for name, r in replies.items()} == dict.fromkeys(
        bad, "report-invalid"
    )
    assert (await progress(connection, test_id)).iterations == 2 * first["pair_count"]


async def test_a_report_on_a_batch_with_no_perturbations_may_not_list_any(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await setup_test(instance, stub_engine, games=200)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        assert batch["perturbations"] == []
        fake = {
            "id": 1,
            "pair_start": 0,
            "pair_count": 1,
            "parameters": [{"name": "Hash", "sign": 1}],
        }
        reply = await worker.report(batch["id"], **report_of((fake, played(fake))))

    assert reply.json()["type"] == "report-invalid", reply.text


async def test_concurrent_perturbations_apply_at_the_k_they_were_issued_with(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))

    async with (
        raw_worker(instance, token, threads=THREADS) as one,
        raw_worker(instance, token, threads=THREADS) as two,
        raw_worker(instance, token, threads=THREADS) as three,
    ):
        a = await one.request_batch()
        b = await two.request_batch()
        assert a is not None
        assert b is not None
        pa, pb = a["perturbations"][0], b["perturbations"][0]
        await one.report(a["id"], **report_of((pa, played(pa, won_pairs=2))))
        await two.report(b["id"], **report_of((pb, played(pb, lost_pairs=1))))
        later = await three.request_batch()

    first = schedule.update((100.0, 1.0), k=1, signs=signs_of(pa), wins=4, losses=0)
    # Issued before the first applied, so still at k = 1, not 5.
    both = schedule.update(first, k=1, signs=signs_of(pb), wins=0, losses=2)
    state = await progress(connection, test_id)
    assert (state.iterations, len(state.samples)) == (8, 2)
    assert state.theta == pytest.approx(both)
    assert [s.iteration for s in state.samples] == [4, 8]
    # A Batch leased after 8 Iterations is issued at k = 9: Scale's sides are 2·c_9 apart.
    assert later is not None
    (_, scale) = schedule.coefficients(9)
    scaled = parameter(later["perturbations"][0], "Scale")
    assert scaled["dev"] - scaled["base"] == pytest.approx(2 * scale.c * scaled["sign"])


async def test_expiry_after_partial_play_frees_every_pair_of_the_unfinished_perturbation(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(
        instance, stub_engine, iterations=1000, pairs_per_perturbation=4
    )

    async with (
        raw_worker(instance, token, threads=THREADS) as dies,
        raw_worker(instance, token, threads=THREADS) as later,
    ):
        lost = await dies.request_batch()
        assert lost is not None
        first, second = lost["perturbations"][:2]
        # The first Perturbation is played whole; two pairs of the second are played
        # but never reported, as they aren't a whole Perturbation.
        await dies.report(lost["id"], **report_of((first, played(first, won_pairs=1))))
        instance.clock.advance(LEASE)
        reissued = await later.request_batch()
        late = await dies.report(
            lost["id"], **report_of((first, played(first, won_pairs=1)), (second, played(second)))
        )

    assert late.json()["type"] == "lease-expired", late.text
    results = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()["results"]
    assert (results["games"], results["pentanomial"]) == (8, [0, 0, 3, 0, 1])
    assert (await progress(connection, test_id)).iterations == first["pair_count"]
    assert reissued is not None
    again = reissued["perturbations"][0]
    assert (again["pair_start"], again["pair_count"]) == (4, 4)
    assert again["id"] != second["id"]
    # Fresh draws: the reissue is a new Perturbation at k = 5, not the old one at k = 1.
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))
    (_, scale) = schedule.coefficients(5)
    scaled = parameter(again, "Scale")
    assert scaled["dev"] - scaled["base"] == pytest.approx(2 * scale.c * scaled["sign"])


async def test_a_gap_left_by_an_expired_lease_goes_out_as_a_shortened_perturbation(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)

    async with (
        raw_worker(instance, token, threads=THREADS) as dies,
        raw_worker(instance, token, threads=2 * THREADS) as bigger,
    ):
        lost = await dies.request_batch()
        assert lost is not None
        first, _, third = lost["perturbations"][:3]
        await dies.report(lost["id"], **report_of((first, played(first)), (third, played(third))))
        instance.clock.advance(LEASE)
        gap = await bigger.request_batch()

    # The bigger worker's Perturbations are 8 pairs, but only pairs 4-7 are free there.
    assert gap is not None
    assert [(p["pair_start"], p["pair_count"]) for p in gap["perturbations"]] == [(4, 4)]
    assert (await progress(connection, test_id)).iterations == first["pair_count"] * 2


async def test_an_spsa_test_finishes_at_exactly_its_iteration_budget(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(
        instance, stub_engine, iterations=30, pairs_per_perturbation=8
    )

    async with (
        raw_worker(instance, token, threads=THREADS) as one,
        raw_worker(instance, token, threads=THREADS) as two,
        raw_worker(instance, token, threads=THREADS) as three,
    ):
        a = await one.request_batch()
        b = await two.request_batch()
        assert a is not None
        assert b is not None
        assert await three.request_batch() is None
        last = await two.report(b["id"], **report_of(*((p, played(p)) for p in b["perturbations"])))
        done = await one.report(
            a["id"], **report_of(*((p, played(p, won_pairs=1)) for p in a["perturbations"]))
        )

    assert last.json()["action"] == "continue", last.text
    assert done.json()["action"] == "stop", done.text
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert test["state"] == "finished"
    assert (test["results"]["games"], sum(test["results"]["pentanomial"])) == (60, 30)
    state = await progress(connection, test_id)
    assert (state.iterations, state.samples[-1].iteration) == (30, 30)
    assert [(s.iteration, s.games) for s in state.samples] == [
        (6, 12),
        (14, 28),
        (22, 44),
        (30, 60),
    ]


async def test_an_older_report_arriving_late_changes_nothing(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first, second = batch["perturbations"][:2]
        older = report_of((first, played(first, won_pairs=1)))
        newer = report_of(
            (first, played(first, won_pairs=1)), (second, played(second, lost_pairs=2))
        )
        replies = [await worker.report(batch["id"], **body) for body in (older, newer)]
        before = await progress(connection, test_id)
        late = await worker.report(batch["id"], **older)

    assert [r.status_code for r in replies] == [HTTPStatus.OK] * 2, replies[0].text
    assert late.status_code == HTTPStatus.OK, late.text
    assert await progress(connection, test_id) == before
    assert [s.iteration for s in before.samples] == [4, 8]
    results = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()["results"]
    assert (results["games"], results["pentanomial"]) == (16, [2, 0, 5, 0, 1])


async def test_a_perturbation_refused_as_expired_is_not_applied_after_a_restart(
    start_instance: StartInstance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    """The refusal is the one in `test_batch_leases.py`; here a report that got through
    would also move θ and add Iterations, from pairs that went back to the test."""
    died = uuid.uuid4()
    async with start_instance() as instance:
        test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)
        before = await progress(connection, test_id)
        async with raw_worker(instance, token, THREADS, died) as dies:
            lost = await dies.request_batch()
            assert lost is not None
            first = lost["perturbations"][0]
            report = report_of((first, played(first, won_pairs=1)))
            # The lease runs out while the instance is up, and nothing else calls.
            instance.clock.advance(LEASE)
            late = await dies.report(lost["id"], **report)
        # The instance is down for longer than a lease.
        instance.clock.advance(2 * LEASE)

    async with start_instance() as instance, raw_worker(instance, token, THREADS, died) as dies:
        again = await dies.report(lost["id"], **report)

    assert late.json()["type"] == "lease-expired", late.text
    assert again.json()["type"] == "lease-expired", again.text
    assert await progress(connection, test_id) == before
