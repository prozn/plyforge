"""`PairResults`: a run of finished pairs, its pentanomial with Dev's wins, losses and
draws."""

import pytest

from plyforge_protocol import PairResults, PerturbationResult, Report


def results(pentanomial: list[int], wins: int, losses: int, draws: int) -> PairResults:
    return PairResults(pentanomial=pentanomial, wins=wins, losses=losses, draws=draws)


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
    assert results(pentanomial, wins, losses, draws).counts_agree() is agree


def test_results_add_up_count_by_count() -> None:
    total = results([1, 0, 0, 0, 1], 2, 2, 0) + results([0, 1, 1, 1, 0], 2, 2, 2)

    assert total == results([1, 1, 1, 1, 1], 4, 4, 2)
    assert total.pairs == 5  # noqa: PLR2004  # the five pairs added


def test_no_results_add_nothing() -> None:
    one = results([0, 0, 0, 0, 1], 2, 0, 0)

    assert sum([one, one], start=PairResults.none()) == results([0, 0, 0, 0, 2], 4, 0, 0)
    assert PairResults.none().pairs == 0


def test_messages_carrying_results_compare_by_their_results_alone() -> None:
    """A Report and a PerturbationResult hold more than their results; their `results`
    are what a report's counts are checked by."""
    report = Report(finished="0", pentanomial=[0, 0, 0, 0, 1], wins=2, losses=0, draws=0)
    perturbation = PerturbationResult(
        id=1, signs={"A": 1}, pentanomial=[0, 0, 0, 0, 1], wins=2, losses=0, draws=0
    )

    assert report.results == perturbation.results == results([0, 0, 0, 0, 1], 2, 0, 0)
    assert report.results != results([0, 0, 1, 0, 0], 1, 1, 0)


@pytest.mark.parametrize(
    ("later", "covers"),
    [
        pytest.param(results([0, 0, 1, 0, 2], 5, 1, 0), True, id="more pairs"),
        pytest.param(results([0, 0, 1, 0, 1], 3, 1, 0), True, id="the same"),
        pytest.param(results([0, 0, 0, 0, 2], 4, 0, 0), False, id="a bucket shrank"),
        pytest.param(results([0, 0, 2, 0, 1], 2, 0, 4), False, id="wins shrank"),
    ],
)
def test_later_results_cover_earlier_ones_when_no_count_shrinks(
    later: PairResults, *, covers: bool
) -> None:
    earlier = results([0, 0, 1, 0, 1], 3, 1, 0)

    assert later.covers(earlier) is covers
