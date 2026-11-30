"""fastchess time controls, `[moves/]seconds[+increment]`, such as `10+0.1` or `40/60`."""

import re

# Groups: moves, seconds, increment. No named groups: the API schema publishes the
# pattern, and JSON Schema patterns are ECMAScript regexes.
TIME_CONTROL = re.compile(r"^(?:(\d+)/)?(\d+(?:\.\d+)?)(?:\+(\d+(?:\.\d+)?))?$")
# Moves each side is assumed to play in a game, to estimate how long a game takes.
MOVES_PER_SIDE = 60


def _parse(tc: str) -> tuple[int | None, float, float | None]:
    """The moves before the clock resets, the base seconds and the increment, with the
    moves and increment None when `tc` leaves them out."""
    match = TIME_CONTROL.match(tc)
    if match is None:
        raise ValueError(f"not a time control: {tc}")
    moves_text, base_text, inc_text = match.groups()
    if moves_text is not None and int(moves_text) == 0:
        raise ValueError("the moves before the clock resets must be at least 1")
    moves = None if moves_text is None else int(moves_text)
    return moves, float(base_text), None if inc_text is None else float(inc_text)


def pair_seconds(tc: str) -> float:
    """About how long one game pair takes, with each side using its whole clock over
    `MOVES_PER_SIDE` moves."""
    moves, base, increment = _parse(tc)
    inc = increment or 0
    periods = MOVES_PER_SIDE / moves if moves else 1
    per_side = base * periods + inc * MOVES_PER_SIDE
    return 2 * 2 * per_side  # two sides, two games


def planned_pair_seconds(tc: str) -> float:
    """`pair_seconds`, counting a pair as at least a second, for sizing Batches and
    pacing tests. A test stored before time controls were checked can't then stop the
    scheduler or give an infinite pace."""
    return max(pair_seconds(tc), 1.0)


def checked_time_control(tc: str) -> str:
    """`tc`, once it parses and gives the engines some time to play."""
    if pair_seconds(tc) <= 0:
        raise ValueError("the time control must give some time or an increment")
    return tc


def _seconds(value: float) -> str:
    """Seconds to the millisecond, without trailing zeros: `20`, `0.2`, `7.125`."""
    return f"{value:.3f}".rstrip("0").rstrip(".")


def scaled_time_control(tc: str, factor: float) -> str:
    """`tc` with its base time and increment multiplied by `factor`, as a worker plays it
    so its engines search as many nodes as at Reference NPS. The moves before the clock
    resets stay as they are."""
    moves, base, increment = _parse(tc)
    scaled = _seconds(base * factor)
    if moves is not None:
        scaled = f"{moves}/{scaled}"
    if increment is not None:
        scaled += f"+{_seconds(increment * factor)}"
    return scaled
