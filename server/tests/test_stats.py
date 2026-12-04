"""The statistics of a test, from its pentanomial counts.

Expected values come from two independent sources in `data/`: the worked examples in
`docs/research/sprt-elo-maths.md` (`stats_fixtures.json`) and Fishtest's own code run by
`tools/fishtest_golden.py` (`fishtest_golden.json`). Whether game counts agree with
their pairs is checked against cases worked by hand.
"""

import json
from pathlib import Path

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from plyforge import stats

DATA = Path(__file__).parent / "data"
SOURCES = ["stats_fixtures.json", "fishtest_golden.json"]
LLR_TOLERANCE = 1e-4
ELO_TOLERANCE = 1e-3


def cases(table: str) -> list:
    return [
        pytest.param(case, id=f"{source.removesuffix('.json')}-{table}-{index}")
        for source in SOURCES
        for index, case in enumerate(json.loads((DATA / source).read_text()).get(table, []))
    ]


def sprt_of(case: dict) -> stats.Sprt:
    return stats.Sprt(
        case["elo0"],
        case["elo1"],
        stats.EloModel(case["model"]),
        alpha=case.get("alpha", 0.05),
        beta=case.get("beta", 0.05),
    )


@pytest.mark.parametrize("case", cases("llr"))
def test_llr_matches_fishtest(case: dict) -> None:
    llr = stats.llr(case["pentanomial"], sprt_of(case))

    assert llr == pytest.approx(case["llr"], abs=LLR_TOLERANCE)


@pytest.mark.parametrize("case", cases("elo"))
def test_elo_and_nelo_match_fishtest(case: dict) -> None:
    elo = stats.elo(case["pentanomial"])
    nelo = stats.nelo(case["pentanomial"])

    assert elo.value == pytest.approx(case["elo"], abs=ELO_TOLERANCE)
    assert elo.error == pytest.approx(case["error"], abs=ELO_TOLERANCE)
    assert elo.los == pytest.approx(case["los"], abs=ELO_TOLERANCE)
    assert nelo.value == pytest.approx(case["nelo"], abs=ELO_TOLERANCE)
    assert nelo.error == pytest.approx(case["nelo_error"], abs=ELO_TOLERANCE)


@pytest.mark.parametrize("case", cases("sprt_elo"))
def test_sprt_elo_matches_fishtest(case: dict) -> None:
    result = stats.sprt_elo(case["pentanomial"], sprt_of(case))

    assert result.elo == pytest.approx(case["elo"], abs=ELO_TOLERANCE)
    assert result.ci == pytest.approx(case["ci"], abs=ELO_TOLERANCE)
    assert result.los == pytest.approx(case["los"], abs=ELO_TOLERANCE)
    assert result.llr == pytest.approx(case["llr"], abs=LLR_TOLERANCE)


@pytest.mark.parametrize("case", cases("eta"))
def test_eta_follows_the_brownian_model(case: dict) -> None:
    eta = stats.eta(case["pentanomial"], sprt_of(case))

    assert eta.pass_probability == pytest.approx(case["pass_probability"], abs=1e-6)
    assert eta.remaining_pairs == pytest.approx(case["remaining_pairs"], rel=1e-6)


@pytest.mark.parametrize("case", cases("eta"))
def test_eta_can_start_from_an_llr_already_worked_out(case: dict) -> None:
    sprt = sprt_of(case)
    current = stats.llr(case["pentanomial"], sprt)

    eta = stats.eta(case["pentanomial"], sprt, current_llr=current)

    assert eta.pass_probability == pytest.approx(case["pass_probability"], abs=1e-6)
    assert eta.remaining_pairs == pytest.approx(case["remaining_pairs"], rel=1e-6)


def test_a_finished_sprt_needs_no_more_pairs() -> None:
    # LLR -8.35 is already below the lower bound.
    eta = stats.eta([10789, 19328, 33806, 19402, 10543], stats.Sprt(0, 2, stats.EloModel.LOGISTIC))

    assert eta == stats.Eta(pass_probability=0.0, remaining_pairs=0.0)


counts = st.integers(min_value=0, max_value=100_000)
pentanomials = st.lists(counts, min_size=5, max_size=5)
models = st.sampled_from(stats.EloModel)
lower_elos = st.floats(min_value=-10, max_value=10)
widths = st.floats(min_value=0.5, max_value=10)


# At least some pairs in each middle cell. On a handful of pairs, or nearly all draws,
# the generalised LLR is not monotone (Fishtest agrees): a win can raise the variance
# more than the score.
realistic_pentanomials = st.tuples(
    st.integers(0, 30_000),
    st.integers(100, 30_000),
    st.integers(100, 60_000),
    st.integers(100, 30_000),
    st.integers(0, 30_000),
).map(list)
# A pair moving up one cell: one of its games goes better for Dev.
better_games = st.sampled_from([(0, 1), (1, 2), (1, 3), (2, 3), (3, 4)])


@given(realistic_pentanomials, better_games, lower_elos, widths, models)
def test_llr_rises_when_a_game_goes_better_for_dev(
    pentanomial: list[int],
    move: tuple[int, int],
    elo0: float,
    width: float,
    model: stats.EloModel,
) -> None:
    worse, better = move
    # Nor is it into an empty cell, whose 1e-3 stand-in then jumps to one pair.
    assume(pentanomial[worse] > 0 and pentanomial[better] > 0)
    improved = list(pentanomial)
    improved[worse] -= 1
    improved[better] += 1
    sprt = stats.Sprt(elo0, elo0 + width, model)

    assert stats.llr(improved, sprt) > stats.llr(pentanomial, sprt)


@given(st.floats(min_value=1e-4, max_value=0.4))
def test_wald_bounds_are_symmetric_when_both_errors_are_equal(error: float) -> None:
    lower, upper = stats.wald_bounds(error, error)

    assert lower == pytest.approx(-upper)
    assert lower < 0 < upper


@given(st.lists(st.integers(1, 10_000), min_size=5, max_size=5))
def test_errors_never_grow_with_the_sample(pentanomial: list[int]) -> None:
    larger = [4 * count for count in pentanomial]

    # The logistic map bends Elo's interval, and clamps it near a 100% score, so only
    # nElo's error exactly halves.
    assert stats.elo(larger).error <= stats.elo(pentanomial).error
    assert stats.nelo(larger).error == pytest.approx(stats.nelo(pentanomial).error / 2, rel=1e-9)
    assert stats.nelo(larger).value == pytest.approx(stats.nelo(pentanomial).value)


@given(pentanomials, lower_elos, widths, models)
def test_the_sprt_interval_contains_its_estimate(
    pentanomial: list[int], elo0: float, width: float, model: stats.EloModel
) -> None:
    result = stats.sprt_elo(pentanomial, stats.Sprt(elo0, elo0 + width, model))

    assert result.ci[0] <= result.elo <= result.ci[1]


@given(pentanomials, lower_elos, widths, models)
def test_the_eta_is_a_probability_and_a_count(
    pentanomial: list[int], elo0: float, width: float, model: stats.EloModel
) -> None:
    eta = stats.eta(pentanomial, stats.Sprt(elo0, elo0 + width, model))

    assert 0 <= eta.pass_probability <= 1
    assert eta.remaining_pairs >= 0


# Each pair's two games, worked by hand from the buckets LL, LD, WL+DD, WD and WW.
@pytest.mark.parametrize(
    ("pentanomial", "wins", "losses", "draws", "agree"),
    [
        pytest.param([0, 0, 0, 0, 1], 2, 0, 0, True, id="WW"),
        pytest.param([0, 0, 0, 0, 1], 1, 0, 1, False, id="WW counted as WD"),
        pytest.param([0, 0, 1, 0, 0], 1, 1, 0, True, id="WL"),
        pytest.param([0, 0, 1, 0, 0], 0, 0, 2, True, id="DD"),
        pytest.param([0, 0, 1, 0, 0], 2, 0, 0, False, id="WL+DD counted as WW"),
        pytest.param([0, 1, 0, 0, 0], 1, 1, 0, False, id="LD counted as WL"),
        pytest.param([0, 0, 1, 0, 0], 1, 0, 0, False, id="one game for a pair"),
        pytest.param([1, 1, 0, 1, 1], 3, 3, 2, True, id="LL LD WD WW"),
        pytest.param([1, 0, 0, 0, 1], 2, 2, 0, True, id="LL WW"),
    ],
)
def test_game_counts_agree_with_the_pairs_they_could_come_from(
    pentanomial: list[int], wins: int, losses: int, draws: int, *, agree: bool
) -> None:
    assert stats.counts_agree(pentanomial, wins, losses, draws) is agree
