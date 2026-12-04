"""SPSA Perturbations: leased with Batches, checked and applied as each one finishes.

Each worker here is a bare protocol client, as in `test_batch_leases.py`, so a test
decides exactly what a worker reports and when it goes quiet. Members can't create
SPSA tests yet, so each starts as a Fixed-games test that `start_spsa_test` turns into
an SPSA test, as creation will.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from conftest import draft, raw_worker, setup_test
from plyforge import models, spsa, tuning
from plyforge.db import Database

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance

LEASE = timedelta(minutes=5)
THREADS = 2
PARAMETERS = (
    spsa.Parameter("Aggression", spsa.Kind.INT, 100, 0, 200, c_end=10, r_end=0.002),
    spsa.Parameter("Scale", spsa.Kind.FLOAT, 1.0, 0.5, 1.5, c_end=0.05, r_end=0.002),
)


async def start_spsa_test(
    instance: Instance,
    stub_engine: StubEngineRepo,
    connection: AsyncConnection,
    iterations: int,
    pairs_per_perturbation: int | None = None,
) -> tuple[int, str]:
    """An SPSA test of PARAMETERS over `iterations` and a worker token; returns the
    test's ID and the token. Its Batches are 10+0.1 like any test's."""
    test_id, token = await setup_test(instance, stub_engine, games=2 * iterations)
    async with Database(connection).session() as db:
        test = await db.get_one(models.Test, test_id)
        tuning.start_spsa(
            test, PARAMETERS, spsa.Settings(iterations=iterations), pairs_per_perturbation
        )
        await db.commit()
    return test_id, token


async def progress(connection: AsyncConnection, test_id: int) -> tuning.Progress:
    async with Database(connection).session() as db:
        return await tuning.progress(db, test_id)


def played(perturbation: dict, wins: int = 0, losses: int = 0) -> dict[str, object]:
    """The result of a whole Perturbation as issued: each pair won, lost or drawn by
    Dev outright, `wins` pairs won and `losses` pairs lost and the rest drawn."""
    pairs = perturbation["pair_count"]
    draws = pairs - wins - losses
    return {
        "id": perturbation["id"],
        "signs": perturbation["signs"],
        "pentanomial": [losses, 0, draws, 0, wins],
        "wins": 2 * wins,
        "losses": 2 * losses,
        "draws": 2 * draws,
    }


def pairs_of(perturbation: dict) -> range:
    start = perturbation["pair_start"]
    return range(start, start + perturbation["pair_count"])


def report_of(*results: tuple[dict, dict[str, object]]) -> dict[str, object]:
    """A cumulative report of whole Perturbations, each with its result."""
    finished = sorted(n for perturbation, _ in results for n in pairs_of(perturbation))
    totals = [0] * 5
    wins = losses = draws = 0
    for _, result in results:
        pentanomial = result["pentanomial"]
        assert isinstance(pentanomial, list)
        totals = [a + b for a, b in zip(totals, pentanomial, strict=True)]
        wins += int(str(result["wins"]))
        losses += int(str(result["losses"]))
        draws += int(str(result["draws"]))
    return {
        "finished": ",".join(map(str, finished)),
        "pentanomial": totals,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "perturbations": [result for _, result in results],
    }


async def test_a_batch_carries_perturbations_of_twice_its_concurrency_issued_at_k_1(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    _, token = await start_spsa_test(instance, stub_engine, connection, iterations=1000)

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
        signs = perturbation["signs"]
        assert all(sign in {1, -1} for sign in signs)
        dev, base = perturbation["dev_options"], perturbation["base_options"]
        # Aggression is rounded with one draw shared by both sides, so they stay 2·c_k
        # apart give or take one; Scale is exactly 1.0 ± c_k, Dev taking the sign.
        assert isinstance(dev["Aggression"], int)
        assert abs(dev["Aggression"] - base["Aggression"] - 2 * aggression.c * signs[0]) <= 1
        assert dev["Scale"] == pytest.approx(1.0 + scale.c * signs[1])
        assert base["Scale"] == pytest.approx(1.0 - scale.c * signs[1])


async def test_a_set_pairs_per_perturbation_sizes_the_perturbations_and_a_gap_shortens_one(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    _, token = await start_spsa_test(
        instance, stub_engine, connection, iterations=30, pairs_per_perturbation=8
    )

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
    test_id, token = await start_spsa_test(instance, stub_engine, connection, iterations=1000)
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbations"][0]
        result = played(first, wins=3)
        replies = [
            await worker.report(batch["id"], **report_of((first, result))),
            await worker.report(batch["id"], **report_of((first, result))),
        ]
        instance.clock.advance(timedelta(seconds=30))
        empty = await worker.report(batch["id"], **report_of())

    assert [r.status_code for r in replies] == [HTTPStatus.OK] * 2, replies[0].text
    assert empty.status_code == HTTPStatus.OK, empty.text
    state = await progress(connection, test_id)
    expected = schedule.update((100.0, 1.0), k=1, signs=first["signs"], wins=6, losses=0)
    assert (state.iterations, len(state.samples)) == (4, 1)
    assert state.theta == pytest.approx(expected)
    assert [(s.iteration, s.games, s.theta) for s in state.samples] == [
        (4, 8, pytest.approx(expected))
    ]
    assert state.samples[0].at == instance.clock.now() - timedelta(seconds=30)


async def test_a_perturbation_reported_with_other_signs_is_refused_and_not_applied(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, connection, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbations"][0]
        flipped = {**played(first, wins=2), "signs": [-sign for sign in first["signs"]]}
        reply = await worker.report(batch["id"], **report_of((first, flipped)))

    assert reply.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, reply.text
    assert reply.json()["type"] == "report-invalid"
    state = await progress(connection, test_id)
    assert (state.theta, state.iterations, state.samples) == ((100.0, 1.0), 0, ())


async def test_reports_that_disagree_with_their_perturbations_are_refused(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, connection, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first, second = batch["perturbations"][:2]
        accepted = await worker.report(
            batch["id"], **report_of((first, played(first, wins=1)), (second, played(second)))
        )
        bad = {
            # Two pairs of the second Perturbation, played but not whole.
            "partial": {**report_of((first, played(first, wins=1))), "finished": "0-5"},
            "rewritten": report_of((first, played(first, losses=1)), (second, played(second))),
            # Older than the last report, but not what it said about the first.
            "stale and rewritten": report_of((first, played(first, losses=1))),
            "listed twice": {
                **report_of((first, played(first, wins=1))),
                "perturbations": [played(first, wins=1)] * 2,
            },
            "totals": {**report_of((first, played(first, wins=1))), "wins": 0, "draws": 8},
            "unlisted": {
                **report_of((first, played(first, wins=1)), (second, played(second))),
                "perturbations": [played(first, wins=1)],
            },
            "unknown": report_of(
                (first, played(first, wins=1)), (second, {**played(second), "id": 0})
            ),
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
        fake = {"id": 1, "signs": [1], "pair_start": 0, "pair_count": 1}
        reply = await worker.report(batch["id"], **report_of((fake, played(fake))))

    assert reply.json()["type"] == "report-invalid", reply.text


async def test_concurrent_perturbations_apply_at_the_k_they_were_issued_with(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, connection, iterations=1000)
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
        await one.report(a["id"], **report_of((pa, played(pa, wins=2))))
        await two.report(b["id"], **report_of((pb, played(pb, losses=1))))
        later = await three.request_batch()

    first = schedule.update((100.0, 1.0), k=1, signs=pa["signs"], wins=4, losses=0)
    # Issued before the first applied, so still at k = 1, not 5.
    both = schedule.update(first, k=1, signs=pb["signs"], wins=0, losses=2)
    state = await progress(connection, test_id)
    assert (state.iterations, len(state.samples)) == (8, 2)
    assert state.theta == pytest.approx(both)
    assert [s.iteration for s in state.samples] == [4, 8]
    # A Batch leased after 8 Iterations is issued at k = 9: Scale's sides are 2·c_9 apart.
    assert later is not None
    (_, scale) = schedule.coefficients(9)
    perturbation = later["perturbations"][0]
    gap = perturbation["dev_options"]["Scale"] - perturbation["base_options"]["Scale"]
    assert gap == pytest.approx(2 * scale.c * perturbation["signs"][1])


async def test_expiry_after_partial_play_frees_every_pair_of_the_unfinished_perturbation(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(
        instance, stub_engine, connection, iterations=1000, pairs_per_perturbation=4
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
        await dies.report(lost["id"], **report_of((first, played(first, wins=1))))
        instance.clock.advance(LEASE)
        reissued = await later.request_batch()
        late = await dies.report(
            lost["id"], **report_of((first, played(first, wins=1)), (second, played(second)))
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
    gap = again["dev_options"]["Scale"] - again["base_options"]["Scale"]
    assert gap == pytest.approx(2 * scale.c * again["signs"][1])


async def test_a_gap_left_by_an_expired_lease_goes_out_as_a_shortened_perturbation(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, connection, iterations=1000)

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
        instance, stub_engine, connection, iterations=30, pairs_per_perturbation=8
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
            a["id"], **report_of(*((p, played(p, wins=1)) for p in a["perturbations"]))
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


async def test_members_cant_create_spsa_tests_or_set_their_defaults_yet(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    await instance.register_stub_engine(stub_engine)
    body = draft({"type": "spsa", "dev_ref": "patch", "base_ref": "main", "games": 20})

    created = await instance.client.post("/api/v1/tests", json=body)
    previewed = await instance.client.post("/api/v1/tests/preview", json=body)
    defaults = [
        await instance.client.get("/api/v1/instance/defaults/spsa"),
        await instance.client.put("/api/v1/engines/stub/defaults/spsa", json={}),
    ]

    assert created.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, created.text
    assert previewed.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, previewed.text
    assert [r.json()["type"] for r in defaults] == ["test-type-unavailable"] * 2


async def test_an_older_report_arriving_late_changes_nothing(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, connection, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first, second = batch["perturbations"][:2]
        older = report_of((first, played(first, wins=1)))
        newer = report_of((first, played(first, wins=1)), (second, played(second, losses=2)))
        replies = [await worker.report(batch["id"], **body) for body in (older, newer)]
        before = await progress(connection, test_id)
        late = await worker.report(batch["id"], **older)

    assert [r.status_code for r in replies] == [HTTPStatus.OK] * 2, replies[0].text
    assert late.status_code == HTTPStatus.OK, late.text
    assert await progress(connection, test_id) == before
    assert [s.iteration for s in before.samples] == [4, 8]
    results = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()["results"]
    assert (results["games"], results["pentanomial"]) == (16, [2, 0, 5, 0, 1])
