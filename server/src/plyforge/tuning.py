"""An SPSA test's stored state: drawing its Perturbations and applying their results.

The maths is in `plyforge.spsa`; this module keeps it in the database. Each Batch of
an SPSA test gets Perturbations that tile its pairs, stored undrawn. Each is drawn here
when its worker is about to play it, the first with the lease and each later one with
the report that finishes the one before: its signs, the schedule index k and both sides'
exact option values, stored before the worker sees them. A report then applies each
Perturbation whose pairs it finished, once, at its stored k and with its stored signs,
so neither the k nor the signs ever come from the worker.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, TypeAdapter
from sqlalchemy import func, select

from plyforge import models, spsa
from plyforge_protocol import (
    PairResults,
    Perturbation,
    PerturbationResult,
    PerturbedParameter,
    Report,
    Sign,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import datetime

    from sqlalchemy import ColumnElement
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.draws import Draws


class StoredParameter(BaseModel):
    """One parameter as an SPSA state stores it, with the constants derived for it, so
    the two can't fall out of step."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    kind: spsa.ParameterKind
    start: float
    minimum: float
    maximum: float
    c_end: float
    r_end: float
    c: float
    a: float


_PARAMETERS = TypeAdapter(list[StoredParameter])

# The pairs each Perturbation covers when a test leaves it automatic (ADR 0008): 16 games
# on a one-game Lane make up for starting fastchess and the engines. The web UI's label for
# automatic, in `testSettings.ts`, names this number.
AUTOMATIC_PAIRS_PER_PERTURBATION = 8


def start_spsa(
    test: models.Test,
    parameters: Sequence[spsa.Parameter],
    settings: spsa.Settings,
    pairs_per_perturbation: int | None,
) -> None:
    """Make a new test an SPSA test of `parameters`, over `settings.iterations` pairs,
    with its constants fixed now and θ at each parameter's start.

    `pairs_per_perturbation` is the pairs each Perturbation covers; None for the
    automatic size. Raises ValueError for settings with no schedule."""
    if pairs_per_perturbation is not None and pairs_per_perturbation < 1:
        msg = "a Perturbation covers at least one pair"
        raise ValueError(msg)
    schedule = spsa.Schedule.derive(parameters, settings)
    stored = [
        StoredParameter(
            name=p.name,
            kind=p.kind,
            start=p.start,
            minimum=p.minimum,
            maximum=p.maximum,
            c_end=p.c_end,
            r_end=p.r_end,
            c=constants.c,
            a=constants.a,
        )
        for p, constants in zip(schedule.parameters, schedule.constants, strict=True)
    ]
    test.type = models.TestType.SPSA
    test.pairs = settings.iterations
    test.spsa = models.SpsaState(
        parameters=_PARAMETERS.dump_python(stored, mode="json"),
        alpha=schedule.alpha,
        gamma=schedule.gamma,
        a_ratio=settings.a_ratio,
        a_offset=schedule.a_offset,
        pairs_per_perturbation=pairs_per_perturbation,
        theta=[float(p.start) for p in parameters],
        iterations=0,
    )


def stored_parameters(state: models.SpsaState) -> list[StoredParameter]:
    return _PARAMETERS.validate_python(state.parameters)


def _schedule(state: models.SpsaState) -> spsa.Schedule:
    parameters = stored_parameters(state)
    return spsa.Schedule(
        parameters=tuple(
            spsa.Parameter(p.name, p.kind, p.start, p.minimum, p.maximum, p.c_end, p.r_end)
            for p in parameters
        ),
        constants=tuple(spsa.Constants(p.c, p.a) for p in parameters),
        alpha=state.alpha,
        gamma=state.gamma,
        a_offset=state.a_offset,
    )


@dataclass(frozen=True)
class CurrentParameter:
    """One parameter as an SPSA test has it now: θ and the magnitude c_k its next
    Perturbation is drawn with."""

    name: str
    value: float
    c: float


def current_parameters(state: models.SpsaState, last_iteration: int) -> list[CurrentParameter]:
    """Each parameter's θ and c_k, in order. k is the Iteration the next Perturbation
    is drawn at, or `last_iteration`, the test's budget, once it has played them all."""
    schedule = _schedule(state)
    k = min(state.iterations + 1, last_iteration)
    return [
        CurrentParameter(p.name, value, coefficients.c)
        for p, value, coefficients in zip(
            schedule.parameters, state.theta, schedule.coefficients(k), strict=True
        )
    ]


def _perturbation_pairs(state: models.SpsaState) -> int:
    """The pairs each whole Perturbation of the test covers."""
    return state.pairs_per_perturbation or AUTOMATIC_PAIRS_PER_PERTURBATION


def batch_pairs(state: models.SpsaState, target: int) -> int:
    """The most pairs a Batch aiming at `target` pairs takes: whole Perturbations, at
    least one."""
    size = _perturbation_pairs(state)
    return max(1, target // size) * size


def split(state: models.SpsaState, pairs: range) -> list[models.Perturbation]:
    """Undrawn Perturbations tiling `pairs`, each covering the test's pairs per
    Perturbation, the last shortened to fit."""
    size = _perturbation_pairs(state)
    return [
        models.Perturbation(pair_start=start, pair_count=min(size, pairs.stop - start))
        for start in range(pairs.start, pairs.stop, size)
    ]


def next_to_play(
    state: models.SpsaState, batch: models.Batch, draws: Draws
) -> models.Perturbation | None:
    """The Batch's first Perturbation not yet applied, drawn now unless it already was, so
    asking again gives the same one; None when all are applied.

    It is drawn from the current θ, at the next Iteration. Its signs and rounding come
    from `draws`, parameter by parameter. The caller holds the test's lock, so no other
    result is applied meanwhile."""
    perturbation = next((p for p in batch.perturbations if p.accepted_at is None), None)
    if perturbation is not None and perturbation.drawn is None:
        perturbation.drawn = _draw(state, draws)
    return perturbation


def _draw(state: models.SpsaState, draws: Draws) -> models.Draw:
    schedule = _schedule(state)
    k = state.iterations + 1
    signs = [draws.sign() for _ in schedule.parameters]
    fractions = [draws.fraction() for _ in schedule.parameters]
    options = schedule.perturb(state.theta, k=k, signs=signs, draws=fractions)
    return models.Draw(k, [int(sign) for sign in signs], list(options.dev), list(options.base))


def protocol_perturbation(
    state: models.SpsaState, perturbation: models.Perturbation
) -> Perturbation:
    """A stored Perturbation, once drawn, as it is sent to the worker: each parameter by
    name, with its sign and values. Raises ValueError for an undrawn one."""
    drawn = perturbation.drawn
    if drawn is None:
        msg = f"Perturbation {perturbation.id} is not drawn"
        raise ValueError(msg)
    return Perturbation(
        id=perturbation.id,
        pair_start=perturbation.pair_start,
        pair_count=perturbation.pair_count,
        parameters=[
            PerturbedParameter(name=p.name, sign=sign, dev=dev, base=base)
            for p, sign, dev, base in zip(
                stored_parameters(state),
                _signs(drawn.signs),
                drawn.dev_options,
                drawn.base_options,
                strict=True,
            )
        ],
    )


def _signs(values: Iterable[int]) -> tuple[Sign, ...]:
    signs: list[Sign] = []
    for value in values:
        if value == 1:
            signs.append(1)
        elif value == -1:
            signs.append(-1)
        else:
            msg = f"a stored sign is 1 or -1, not {value}"
            raise ValueError(msg)
    return tuple(signs)


class ResultsError(ValueError):
    """A report's Perturbations don't fit the Batch, the signs they were drawn with or the
    report's own totals."""


@dataclass(frozen=True)
class FinishedPerturbation:
    """A Perturbation a report finishes for the first time, as it was drawn, and its
    result."""

    perturbation: models.Perturbation
    drawn: models.Draw
    result: PerturbationResult


def _pairs(perturbation: models.Perturbation) -> range:
    return range(perturbation.pair_start, perturbation.pair_start + perturbation.pair_count)


def _checked_draw(
    perturbation: models.Perturbation, result: PerturbationResult, names: list[str]
) -> models.Draw:
    """What the Perturbation was drawn with, once the result fits it: all its pairs, played
    with its signs for the parameters `names`. Raises ResultsError otherwise."""
    drawn = perturbation.drawn
    if drawn is None:
        raise ResultsError(f"Perturbation {result.id} is not drawn yet.")
    if result.signs != dict(zip(names, _signs(drawn.signs), strict=True)):
        raise ResultsError(f"Perturbation {result.id} has other signs than it was drawn with.")
    if result.pairs != perturbation.pair_count:
        raise ResultsError(f"Perturbation {result.id} counts other pairs than its own.")
    if not result.counts_agree():
        raise ResultsError(f"Perturbation {result.id}'s game counts don't match its pairs.")
    return drawn


def finished_perturbations(
    state: models.SpsaState | None, batch: models.Batch, report: Report, finished: set[int]
) -> list[FinishedPerturbation]:
    """The Perturbations the report finishes for the first time, with their results.

    A Batch of an SPSA test counts whole Perturbations only: the report's `finished`
    pairs must be exactly those of the Perturbations it lists, each drawn and played
    with the signs it was drawn with, and its totals theirs. A Perturbation already applied
    must have the same result as before. Raises ResultsError for a report that breaks
    any of these, and for one that lists Perturbations in another test's Batch."""
    if state is None or not batch.perturbations:
        if report.perturbations:
            raise ResultsError("The Batch has no Perturbations to report.")
        return []
    names = [p.name for p in stored_parameters(state)]
    stored = {perturbation.id: perturbation for perturbation in batch.perturbations}
    seen: set[int] = set()
    covered: set[int] = set()
    new = []
    for result in report.perturbations:
        perturbation = stored.get(result.id)
        if perturbation is None:
            raise ResultsError(f"Perturbation {result.id} is not one of the Batch's.")
        if result.id in seen:
            raise ResultsError(f"The report lists Perturbation {result.id} twice.")
        seen.add(result.id)
        drawn = _checked_draw(perturbation, result, names)
        if perturbation.accepted_at is None:
            new.append(FinishedPerturbation(perturbation, drawn, result))
        elif perturbation.results != result.results:
            raise ResultsError(f"The report counts Perturbation {result.id} differently.")
        covered.update(_pairs(perturbation))
    if covered != finished:
        raise ResultsError("The finished pairs are not those of whole Perturbations.")
    total = sum((result.results for result in report.perturbations), start=PairResults.empty())
    if total != report.results:
        raise ResultsError("The report's totals are not those of its Perturbations.")
    return sorted(new, key=lambda finished: finished.perturbation.id)


def apply(
    db: AsyncSession,
    test: models.Test,
    finished: Sequence[FinishedPerturbation],
    now: datetime,
) -> None:
    """Apply each newly finished Perturbation once, in the order they were stored: θ
    moves by its result at the k it was drawn at, the Iterations advance by its
    pairs, and a sample of θ is kept."""
    state = test.spsa
    if state is None or not finished:
        return
    schedule = _schedule(state)
    theta = tuple(state.theta)
    iterations = state.iterations
    for done in finished:
        perturbation, drawn, result = done.perturbation, done.drawn, done.result
        theta = schedule.update(
            theta,
            k=drawn.k,
            signs=_signs(drawn.signs),
            wins=result.wins,
            losses=result.losses,
        )
        iterations += perturbation.pair_count
        perturbation.accepted_at = now
        perturbation.results = result.results
        db.add(
            models.SpsaSample(
                test_id=test.id,
                iteration=iterations,
                games=2 * iterations,
                at=now,
                theta=list(theta),
            )
        )
    state.theta = list(theta)
    state.iterations = iterations
    state.samples += len(finished)


@dataclass(frozen=True)
class Sample:
    iteration: int
    games: int
    at: datetime
    theta: tuple[float, ...]


@dataclass(frozen=True)
class Progress:
    """An SPSA test's current θ and Iterations, and its samples, oldest first."""

    theta: tuple[float, ...]
    iterations: int
    samples: tuple[Sample, ...]


async def progress(db: AsyncSession, test_id: int) -> Progress:
    """The SPSA test's progress. Raises LookupError for a test that isn't SPSA."""
    state = await db.get(models.SpsaState, test_id, populate_existing=True)
    if state is None:
        msg = f"test {test_id} is not an SPSA test"
        raise LookupError(msg)
    return Progress(
        theta=tuple(state.theta), iterations=state.iterations, samples=await samples(db, test_id)
    )


async def samples(db: AsyncSession, test_id: int) -> tuple[Sample, ...]:
    """The test's samples of θ, oldest first; none for a test that isn't SPSA."""
    return await _samples(db, models.SpsaSample.test_id == test_id)


async def latest_samples(db: AsyncSession, test_id: int) -> tuple[Sample, ...]:
    """The samples the test's latest accepted report added, oldest first: every sample
    stamped with the latest time. None before the first."""
    sample = models.SpsaSample
    latest = select(func.max(sample.at)).where(sample.test_id == test_id).scalar_subquery()
    return await _samples(db, sample.test_id == test_id, sample.at == latest)


async def _samples(db: AsyncSession, *where: ColumnElement[bool]) -> tuple[Sample, ...]:
    rows = await db.scalars(select(models.SpsaSample).where(*where).order_by(models.SpsaSample.id))
    return tuple(Sample(s.iteration, s.games, s.at, tuple(s.theta)) for s in rows)
