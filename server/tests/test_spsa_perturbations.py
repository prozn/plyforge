"""SPSA Perturbations: each drawn when it is about to be played, then checked and applied
as it finishes. A Batch's first comes with its lease, each later one with the reply to
the report that finishes the one before.

Each worker here is a bare protocol client, as in `test_batch_leases.py`, so a test
decides exactly what a worker reports and when it goes quiet. Each test is created as
a member creates one, through the API.
"""

import uuid
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, TypedDict

import pytest

from conftest import race, raw_worker, setup_test, spsa_draft
from plyforge import spsa, tuning
from plyforge.db import Database

if TYPE_CHECKING:
    from collections.abc import Iterable

    import httpx2
    from sqlalchemy.ext.asyncio import AsyncConnection
    from stub_engine import StubEngineRepo

    from conftest import Instance, RawWorker, StartInstance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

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
    client: httpx2.AsyncClient,
    iterations: int,
    pairs_per_perturbation: int | None = None,
    **settings: object,
) -> int:
    """Create an SPSA test of PARAMETERS on the stub engine, `patch` against `main`,
    over `iterations`, with the instance's SPSA defaults for all but `settings`, as
    `client`'s account; returns its ID."""
    body = spsa_draft(
        parameters=parameter_settings(PARAMETERS),
        iterations=iterations,
        pairs_per_perturbation=pairs_per_perturbation,
        **settings,
    )
    created = await client.post("/api/v1/tests", json=body)
    assert created.status_code == HTTPStatus.CREATED, created.text
    return created.json()["id"]


async def start_spsa_test(
    instance: Instance,
    stub_engine: StubEngineRepo,
    iterations: int,
    pairs_per_perturbation: int | None = 4,
) -> tuple[int, str]:
    """An SPSA test of PARAMETERS over `iterations` and a worker token; returns the
    test's ID and the token. Its Batches, on a Lane's one slot, are 28 pairs at 5+0.05."""
    await instance.register_stub_engine(stub_engine)
    test_id = await create_spsa_test(
        instance.client, iterations, pairs_per_perturbation, tc="5+0.05"
    )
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
    """The result of a whole Perturbation as drawn: each pair won, lost or drawn by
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


async def play_out(
    worker: RawWorker, batch: dict, won_pairs: int = 0
) -> tuple[list[dict], httpx2.Response]:
    """Play the Batch's Perturbations as they are drawn, `won_pairs` of each won by Dev,
    until a reply carries no more; returns them and the last reply."""
    results: list[tuple[dict, Result]] = []
    upcoming = batch["perturbation"]
    while True:
        results.append((upcoming, played(upcoming, won_pairs=won_pairs)))
        reply = await worker.report(batch["id"], **report_of(*results))
        assert reply.status_code == HTTPStatus.OK, reply.text
        upcoming = reply.json()["perturbation"]
        if upcoming is None:
            return [perturbation for perturbation, _ in results], reply


def drawn_at(perturbation: dict, k: int, theta: tuple[float, ...] = (100.0, 1.0)) -> None:
    """Check the Perturbation was drawn from `theta` at `k`, on a test of 1000 Iterations."""
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))
    (aggression, scale) = schedule.coefficients(k)
    tuned, scaled = parameter(perturbation, "Aggression"), parameter(perturbation, "Scale")
    # Scale is exactly θ ± c_k, Dev taking the sign. Aggression is rounded with one draw
    # shared by both sides, so they stay 2·c_k apart give or take one.
    assert scaled["dev"] == pytest.approx(theta[1] + scale.c * scaled["sign"])
    assert scaled["base"] == pytest.approx(theta[1] - scale.c * scaled["sign"])
    assert isinstance(tuned["dev"], int)
    assert abs(tuned["dev"] - (theta[0] + aggression.c * tuned["sign"])) <= 1
    assert abs(tuned["dev"] - tuned["base"] - 2 * aggression.c * tuned["sign"]) <= 1


async def test_a_batch_carries_its_first_perturbation_of_twice_its_concurrency_drawn_at_k_1(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await start_spsa_test(
        instance, stub_engine, iterations=1000, pairs_per_perturbation=None
    )

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()

    assert batch is not None
    # 28 pairs fill 15 minutes at 5+0.05 on the Lane's one slot, which plays two a
    # Perturbation, and only the first is drawn.
    assert (batch["pair_start"], batch["pair_count"]) == (0, 28)
    first = batch["perturbation"]
    assert (first["pair_start"], first["pair_count"]) == (0, 2)
    assert [p["name"] for p in first["parameters"]] == ["Aggression", "Scale"]
    drawn_at(first, k=1)


async def test_the_report_finishing_a_perturbation_brings_the_next_drawn_from_its_result(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))
    instance.draws.queue_signs(1, 1, -1, 1)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbation"]
        won = played(first, won_pairs=3)
        reply = await worker.report(batch["id"], **report_of((first, won)))
        second = reply.json()["perturbation"]
        lost = played(second, lost_pairs=2)
        await worker.report(batch["id"], **report_of((first, won), (second, lost)))

    after_first = schedule.update((100.0, 1.0), k=1, signs=(1, 1), wins=6, losses=0)
    assert (second["pair_start"], second["pair_count"]) == (4, 4)
    assert signs_of(second) == [-1, 1]
    drawn_at(second, k=5, theta=after_first)
    # Applied at the k it was drawn at.
    after_second = schedule.update(after_first, k=5, signs=(-1, 1), wins=0, losses=4)
    state = await progress(connection, test_id)
    assert state.iterations == 8  # two Perturbations of four
    assert state.theta == pytest.approx(after_second)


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
        in_whole, _ = await play_out(first, whole)
        in_rest, _ = await play_out(second, rest)

    # 28 pairs a Batch hold three whole Perturbations of 8; the last 6 of the 30
    # Iterations make one shortened Perturbation.
    assert [(p["pair_start"], p["pair_count"]) for p in in_whole] == [
        (0, 8),
        (8, 8),
        (16, 8),
    ]
    assert [(p["pair_start"], p["pair_count"]) for p in in_rest] == [(24, 6)]


async def test_a_finished_perturbation_is_applied_once_at_the_k_it_was_drawn_at(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbation"]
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
        first = batch["perturbation"]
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
        first = batch["perturbation"]
        one = await worker.report(batch["id"], **report_of((first, played(first, won_pairs=1))))
        second = one.json()["perturbation"]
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
        assert batch["perturbation"] is None
        fake = {
            "id": 1,
            "pair_start": 0,
            "pair_count": 1,
            "parameters": [{"name": "Hash", "sign": 1}],
        }
        reply = await worker.report(batch["id"], **report_of((fake, played(fake))))

    assert reply.json()["type"] == "report-invalid", reply.text


async def test_a_perturbation_is_drawn_from_other_workers_results_too_and_applied_at_its_own_k(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)
    schedule = spsa.Schedule.derive(PARAMETERS, spsa.Settings(iterations=1000))
    instance.draws.queue_signs(1, 1, -1, 1)

    async with (
        raw_worker(instance, token, threads=THREADS) as one,
        raw_worker(instance, token, threads=THREADS) as two,
    ):
        a = await one.request_batch()
        b = await two.request_batch()
        assert a is not None
        assert b is not None
        pa, pb = a["perturbation"], b["perturbation"]
        await one.report(a["id"], **report_of((pa, played(pa, won_pairs=2))))
        reply = await two.report(b["id"], **report_of((pb, played(pb, lost_pairs=1))))

    first = schedule.update((100.0, 1.0), k=1, signs=(1, 1), wins=4, losses=0)
    # Drawn before the first applied, so still at k = 1, not 5.
    both = schedule.update(first, k=1, signs=(-1, 1), wins=0, losses=2)
    state = await progress(connection, test_id)
    assert state.theta == pytest.approx(both)
    assert [s.iteration for s in state.samples] == [4, 8]
    # The second worker's next follows both results: eight Iterations, so k = 9.
    drawn_at(reply.json()["perturbation"], k=9, theta=both)


async def test_a_retried_report_gets_the_same_next_perturbation(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await start_spsa_test(instance, stub_engine, iterations=1000)

    async with (
        raw_worker(instance, token, threads=THREADS) as worker,
        raw_worker(instance, token, threads=THREADS) as other,
    ):
        batch = await worker.request_batch()
        others = await other.request_batch()
        assert batch is not None
        assert others is not None
        first, theirs = batch["perturbation"], others["perturbation"]
        before = await worker.report(batch["id"], **report_of())
        report = report_of((first, played(first, won_pairs=1)))
        drew = await worker.report(batch["id"], **report)
        # θ and the Iterations move on before the retry, which changes nothing in it.
        await other.report(others["id"], **report_of((theirs, played(theirs, won_pairs=4))))
        retried = await worker.report(batch["id"], **report)
        older = await worker.report(batch["id"], **report_of())

    # Until the first is finished, it is the one to play.
    assert before.json()["perturbation"] == first
    following = drew.json()["perturbation"]
    assert following["id"] != first["id"]
    assert retried.json()["perturbation"] == older.json()["perturbation"] == following


async def test_a_report_of_a_perturbation_not_yet_drawn_is_refused(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbation"]
        # The Batch's second Perturbation, guessed: stored with the first, right after it.
        guessed = {**first, "id": first["id"] + 1, "pair_start": 4}
        refused = await worker.report(
            batch["id"], **report_of((first, played(first)), (guessed, played(guessed)))
        )
        accepted = await worker.report(batch["id"], **report_of((first, played(first))))

    assert refused.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, refused.text
    assert refused.json()["type"] == "report-invalid"
    assert refused.json()["detail"] == f"Perturbation {guessed['id']} is not drawn yet."
    # It was the one drawn next, and nothing of the refused report counted.
    assert accepted.json()["perturbation"]["id"] == guessed["id"]
    assert (await progress(connection, test_id)).iterations == first["pair_count"]


@pytest.mark.parametrize("action", ["pause", "cancel"])
async def test_a_report_told_to_stop_carries_no_next_perturbation(
    instance: Instance, stub_engine: StubEngineRepo, action: str
) -> None:
    """A pause ends the lease with the report; a cancel, as any closed test does, leaves
    it running for the worker's last report."""
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbation"]
        acted = await instance.client.post(f"/api/v1/tests/{test_id}/{action}")
        reply = await worker.report(batch["id"], **report_of((first, played(first))))

    assert acted.is_success, acted.text
    assert (reply.json()["action"], reply.json()["perturbation"]) == ("stop", None)


async def test_reports_and_leases_at_once_each_draw_from_every_result_before_them(
    start_instance: StartInstance, own_database: str, stub_engine: StubEngineRepo
) -> None:
    """Both wait for the test's lock, held elsewhere, so both read the test before the
    first report's result is in. The second report and the lease must still draw after it."""
    lock = "SELECT 1 FROM tests FOR UPDATE"
    async with start_instance(database=Database.connect(own_database)) as instance:
        _, token = await start_spsa_test(instance, stub_engine, iterations=1000)
        async with (
            raw_worker(instance, token, threads=THREADS) as one,
            raw_worker(instance, token, threads=THREADS) as two,
            raw_worker(instance, token, threads=THREADS) as three,
        ):
            a = await one.request_batch()
            b = await two.request_batch()
            assert a is not None
            assert b is not None
            pa, pb = a["perturbation"], b["perturbation"]
            reports = await race(
                own_database,
                lock,
                lambda: one.report(a["id"], **report_of((pa, played(pa)))),
                lambda: two.report(b["id"], **report_of((pb, played(pb)))),
                at="SELECT tests.id",
            )
            pa2 = reports[0].json()["perturbation"]
            _, leased = await race(
                own_database,
                lock,
                lambda: one.report(a["id"], **report_of((pa, played(pa)), (pa2, played(pa2)))),
                three.ask,
                at="SELECT tests.id",
            )

    # Every pair is drawn, so θ stays at its start and only k moves.
    first, second = (reply.json()["perturbation"] for reply in reports)
    drawn_at(first, k=5)
    drawn_at(second, k=9)
    drawn_at(leased.json()["batch"]["perturbation"], k=13)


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
        first = lost["perturbation"]
        # The first Perturbation is played whole; two pairs of the second are played
        # but never reported, as they aren't a whole Perturbation. The rest are undrawn.
        reply = await dies.report(lost["id"], **report_of((first, played(first, won_pairs=1))))
        second = reply.json()["perturbation"]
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
    # Every pair but the first four, drawn or not.
    assert (reissued["pair_start"], reissued["pair_count"]) == (4, 24)
    again = reissued["perturbation"]
    assert (again["pair_start"], again["pair_count"]) == (4, 4)
    assert again["id"] != second["id"]
    # A fresh draw, not the old one at the same k.
    theta = (await progress(connection, test_id)).theta
    drawn_at(again, k=5, theta=theta)


async def test_a_gap_left_by_an_expired_lease_goes_out_on_its_own(
    instance: Instance, stub_engine: StubEngineRepo
) -> None:
    _, token = await start_spsa_test(
        instance, stub_engine, iterations=1000, pairs_per_perturbation=8
    )

    async with (
        raw_worker(instance, token, threads=THREADS) as dies,
        raw_worker(instance, token, threads=THREADS) as plays,
        raw_worker(instance, token, threads=THREADS) as fills,
    ):
        lost = await dies.request_batch()
        after = await plays.request_batch()
        assert lost is not None
        assert after is not None
        assert after["pair_start"] == 24  # right after the lost Batch
        results = []
        upcoming = lost["perturbation"]
        while upcoming["pair_start"] < 16:  # all but its last Perturbation
            results.append((upcoming, played(upcoming)))
            reply = await dies.report(lost["id"], **report_of(*results))
            upcoming = reply.json()["perturbation"]
        instance.clock.advance(LEASE / 2)
        await plays.report(after["id"], **report_of())
        instance.clock.advance(LEASE / 2)
        gap = await fills.request_batch()

    # A Batch usually has three Perturbations of 8, but only pairs 16-23 are free there.
    assert gap is not None
    assert (gap["pair_start"], gap["pair_count"]) == (16, 8)
    perturbation = gap["perturbation"]
    assert (perturbation["pair_start"], perturbation["pair_count"]) == (16, 8)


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
        _, last = await play_out(two, b)
        _, done = await play_out(one, a, won_pairs=1)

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


async def test_a_batch_that_expired_with_undrawn_perturbations_doesnt_change_the_budget(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(
        instance, stub_engine, iterations=20, pairs_per_perturbation=4
    )

    async with (
        raw_worker(instance, token, threads=THREADS) as dies,
        raw_worker(instance, token, threads=THREADS) as finishes,
    ):
        lost = await dies.request_batch()
        assert lost is not None
        first = lost["perturbation"]
        await dies.report(lost["id"], **report_of((first, played(first))))
        instance.clock.advance(LEASE)
        rest = await finishes.request_batch()
        assert rest is not None
        _, done = await play_out(finishes, rest)

    assert done.json()["action"] == "stop", done.text
    assert (rest["pair_start"], rest["pair_count"]) == (4, 16)
    test = (await instance.client.get(f"/api/v1/tests/{test_id}")).json()
    assert (test["state"], test["results"]["games"]) == ("finished", 40)
    assert [s.iteration for s in (await progress(connection, test_id)).samples] == [
        4,
        8,
        12,
        16,
        20,
    ]


async def test_an_older_report_arriving_late_changes_nothing(
    instance: Instance, stub_engine: StubEngineRepo, connection: AsyncConnection
) -> None:
    test_id, token = await start_spsa_test(instance, stub_engine, iterations=1000)

    async with raw_worker(instance, token, threads=THREADS) as worker:
        batch = await worker.request_batch()
        assert batch is not None
        first = batch["perturbation"]
        older = report_of((first, played(first, won_pairs=1)))
        replies = [await worker.report(batch["id"], **older)]
        second = replies[0].json()["perturbation"]
        newer = report_of(
            (first, played(first, won_pairs=1)), (second, played(second, lost_pairs=2))
        )
        replies.append(await worker.report(batch["id"], **newer))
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
            first = lost["perturbation"]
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
