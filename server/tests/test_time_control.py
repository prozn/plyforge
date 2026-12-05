"""Time controls: a clock, movetime, nodes or depth, and how each is checked, scaled to a
worker's speed and paced."""

import pytest

from plyforge.time_control import (
    checked_time_control,
    pair_seconds,
    planned_pair_seconds,
    plays_on_time,
    scaled_time_control,
)

# The most milliseconds or nodes fastchess reads, as a signed 64-bit number.
INT64_MAX = 9223372036854775807


@pytest.mark.parametrize(
    "tc",
    [
        "10+0.1",
        "40/60",
        "8",
        "MT=100",
        "N=25000",
        "D=1",
        "D=255",
        f"N={INT64_MAX}",
        f"MT={INT64_MAX}",
    ],
)
def test_each_form_is_accepted(tc: str) -> None:
    assert checked_time_control(tc) == tc


@pytest.mark.parametrize(
    ("tc", "message"),
    [
        ("0", "some time"),
        ("0+0", "some time"),
        ("0/10", "at least 1"),
        ("D=256", "at most 255"),
        (f"N={INT64_MAX + 1}", f"at most {INT64_MAX}"),
        (f"MT={INT64_MAX + 1}", f"at most {INT64_MAX}"),
    ],
)
def test_a_time_control_that_gives_nothing_to_search_is_refused(tc: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        checked_time_control(tc)


@pytest.mark.parametrize(
    "tc",
    [
        "MT=0",
        "N=0",
        "D=0",
        "MT=-5",
        "N=-1",
        "MT=1.5",
        "N=100.0",
        "D=2.5",
        "mt=100",
        "MT=",
        "MT=100+1",
        "N=100 D=5",
        "S=10",
    ],
)
def test_anything_but_the_four_forms_is_refused(tc: str) -> None:
    with pytest.raises(ValueError, match="not a time control"):
        checked_time_control(tc)


@pytest.mark.parametrize(
    ("tc", "factor", "scaled"),
    [
        ("10+0.1", 2.0, "20+0.2"),
        ("40/60", 2.0, "40/120"),
        ("8", 0.5, "4"),
        ("MT=100", 2.0, "MT=200"),
        ("MT=100", 1.234, "MT=123"),
        ("MT=1", 0.1, "MT=1"),  # never less than a millisecond
        ("MT=9007199254740993", 1.0, "MT=9007199254740993"),  # past a float's whole numbers
        (f"MT={INT64_MAX}", 3.0, f"MT={INT64_MAX}"),  # never more than fastchess reads
        ("N=25000", 2.0, "N=25000"),
        ("D=12", 2.0, "D=12"),
    ],
)
def test_the_nps_factor_scales_clocks_and_movetime_but_not_nodes_or_depth(
    tc: str, factor: float, scaled: str
) -> None:
    assert scaled_time_control(tc, factor) == scaled


@pytest.mark.parametrize(
    ("tc", "seconds"),
    [
        ("10+0.1", 64.0),  # 10 s + 60 x 0.1 s a side, two sides, two games
        ("40/60", 360.0),  # 60 moves is one and a half 40-move periods of 60 s
        ("MT=100", 24.0),  # 0.1 s a move
        ("N=25000", 6.0),  # 0.025 s a move at 1M Reference NPS
        ("D=12", 240.0),  # a guessed second a move
    ],
)
def test_a_pair_takes_each_forms_nominal_pace(tc: str, seconds: float) -> None:
    assert pair_seconds(tc, reference_nps=1_000_000) == pytest.approx(seconds)


@pytest.mark.parametrize(
    ("tc", "timed"),
    [("10+0.1", True), ("40/60", True), ("MT=100", True), ("N=25000", False), ("D=12", False)],
)
def test_only_clocks_and_movetime_play_on_time(tc: str, *, timed: bool) -> None:
    assert plays_on_time(tc) is timed


@pytest.mark.parametrize(
    ("tc", "seconds"),
    [
        ("MT=1", 0.24),  # the nominal pace, however short
        ("0+0", 1.0),  # a stored time control from before they were checked
    ],
)
def test_batches_are_planned_at_the_nominal_pace(tc: str, seconds: float) -> None:
    assert planned_pair_seconds(tc, reference_nps=1_000_000) == pytest.approx(seconds)
