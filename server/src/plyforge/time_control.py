"""A test's time control: the one search limit both sides play every game at.

It takes one of four forms:

- a fastchess clock, `[moves/]seconds[+increment]`, such as `10+0.1` or `40/60`;
- `MT=<ms>`, a fixed movetime in milliseconds;
- `N=<nodes>`, a fixed number of nodes a move;
- `D=<depth>`, a fixed depth a move, at most `MAX_DEPTH`.
"""

import enum
import re
from dataclasses import dataclass

# Groups: moves, seconds and increment of a clock; then the prefix and number of a
# fixed limit. No named groups: the API schema publishes the pattern, and JSON Schema
# patterns are ECMAScript regexes.
TIME_CONTROL = re.compile(
    r"^(?:(?:(\d+)/)?(\d+(?:\.\d+)?)(?:\+(\d+(?:\.\d+)?))?|(MT|N|D)=([1-9]\d*))$"
)
# Moves each side is assumed to play in a game, to estimate how long a game takes.
MOVES_PER_SIDE = 60
# The deepest fixed depth a test may search.
MAX_DEPTH = 255
# The nominal time a fixed depth takes a move: no speed predicts it, so a guess.
DEPTH_SECONDS_PER_MOVE = 1.0


class Limit(enum.StrEnum):
    CLOCK = "clock"
    MOVETIME = "movetime"
    NODES = "nodes"
    DEPTH = "depth"


_PREFIXES = {"MT": Limit.MOVETIME, "N": Limit.NODES, "D": Limit.DEPTH}


@dataclass(frozen=True)
class _Clock:
    """The moves before the clock resets, the base seconds and the increment, with the
    moves and increment None when the time control leaves them out."""

    moves: int | None
    base: float
    increment: float | None


@dataclass(frozen=True)
class _Fixed:
    """A movetime in milliseconds, nodes or depth a move."""

    limit: Limit
    value: int


def _parse(tc: str) -> _Clock | _Fixed:
    match = TIME_CONTROL.match(tc)
    if match is None:
        raise ValueError(
            f"not a time control: {tc}. Give a clock such as 10+0.1 or 40/60, "
            "or MT=<ms>, N=<nodes> or D=<depth>"
        )
    moves_text, base_text, inc_text, prefix, value_text = match.groups()
    if prefix is not None:
        return _Fixed(_PREFIXES[prefix], int(value_text))
    if moves_text is not None and int(moves_text) == 0:
        raise ValueError("the moves before the clock resets must be at least 1")
    moves = None if moves_text is None else int(moves_text)
    return _Clock(moves, float(base_text), None if inc_text is None else float(inc_text))


def _clock_seconds_per_side(clock: _Clock) -> float:
    """The clock time one side has over `MOVES_PER_SIDE` moves."""
    inc = clock.increment or 0
    periods = MOVES_PER_SIDE / clock.moves if clock.moves else 1
    return clock.base * periods + inc * MOVES_PER_SIDE


def checked_time_control(tc: str) -> str:
    """`tc`, once it parses and gives the engines something to search."""
    parsed = _parse(tc)
    match parsed:
        case _Clock() if _clock_seconds_per_side(parsed) <= 0:
            raise ValueError("the time control must give some time or an increment")
        case _Fixed(limit=Limit.DEPTH, value=depth) if depth > MAX_DEPTH:
            raise ValueError(f"the depth must be at most {MAX_DEPTH}")
        case _:
            return tc


def plays_on_time(tc: str) -> bool:
    """Whether `tc` is played on time, a clock or a movetime: then the NPS factor scales
    it, a worker over the factor limit is too slow for it, and time forfeits count. A
    fixed number of nodes or depth searches the same whatever the worker's speed."""
    parsed = _parse(tc)
    return isinstance(parsed, _Clock) or parsed.limit == Limit.MOVETIME


def pair_seconds(tc: str, reference_nps: float) -> float:
    """About how long one game pair takes at `reference_nps`, with each side playing
    `MOVES_PER_SIDE` moves: using its whole clock, its movetime on every move, its nodes
    at `reference_nps`, or `DEPTH_SECONDS_PER_MOVE` at a fixed depth."""
    match _parse(tc):
        case _Clock() as clock:
            per_side = _clock_seconds_per_side(clock)
        case _Fixed(limit=Limit.MOVETIME, value=ms):
            per_side = ms / 1000 * MOVES_PER_SIDE
        case _Fixed(limit=Limit.NODES, value=nodes):
            per_side = nodes / reference_nps * MOVES_PER_SIDE
        case _Fixed():
            per_side = DEPTH_SECONDS_PER_MOVE * MOVES_PER_SIDE
    return 2 * 2 * per_side  # two sides, two games


def planned_pair_seconds(tc: str, reference_nps: float) -> float:
    """`pair_seconds`, counting a pair as at least a second, for sizing Batches and
    pacing tests. A test stored before time controls were checked can't then stop the
    scheduler or give an infinite pace."""
    return max(pair_seconds(tc, reference_nps), 1.0)


def _seconds(value: float) -> str:
    """Seconds to the millisecond, without trailing zeros: `20`, `0.2`, `7.125`."""
    return f"{value:.3f}".rstrip("0").rstrip(".")


def scaled_time_control(tc: str, factor: float) -> str:
    """`tc` as a worker plays it so its engines search as many nodes as at Reference
    NPS: a clock's base time and increment, or a movetime to the whole millisecond and
    at least one, multiplied by `factor`. A clock's moves before it resets, nodes and
    depth stay as they are."""
    match _parse(tc):
        case _Fixed(limit=Limit.MOVETIME, value=ms):
            return f"MT={max(1, round(ms * factor))}"
        case _Fixed():
            return tc
        case _Clock(moves=moves, base=base, increment=increment):
            scaled = _seconds(base * factor)
            if moves is not None:
                scaled = f"{moves}/{scaled}"
            if increment is not None:
                scaled += f"+{_seconds(increment * factor)}"
            return scaled
