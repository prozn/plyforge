"""A test's time control, as the instance stores it and sends it to workers.

It takes one of four forms:

- a fastchess clock, `[moves/]seconds[+increment]`, such as `10+0.1` or `40/60`;
- `MT=<ms>`, a fixed movetime in milliseconds;
- `N=<nodes>`, a fixed number of nodes a move;
- `D=<depth>`, a fixed depth a move.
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


class FixedLimit(enum.StrEnum):
    """What a time control other than a clock fixes for every move."""

    MOVETIME = "MT"
    NODES = "N"
    DEPTH = "D"


@dataclass(frozen=True)
class Clock:
    """The moves before the clock resets, the base seconds and the increment, with the
    moves and increment None when the time control leaves them out."""

    moves: int | None
    base: float
    increment: float | None


@dataclass(frozen=True)
class Fixed:
    """A movetime in milliseconds, or the nodes or depth of every move."""

    limit: FixedLimit
    value: int


def parse_time_control(tc: str) -> Clock | Fixed:
    """`tc` as a clock or a fixed limit. A clock's moves before it resets are at least
    one, and a fixed limit's value is a whole number of at least one."""
    match = TIME_CONTROL.match(tc)
    if match is None:
        raise ValueError(
            f"not a time control: {tc}. Give a clock such as 10+0.1 or 40/60, "
            "or MT=<ms>, N=<nodes> or D=<depth>"
        )
    moves_text, base_text, inc_text, prefix, value_text = match.groups()
    if prefix is not None:
        return Fixed(FixedLimit(prefix), int(value_text))
    if moves_text is not None and int(moves_text) == 0:
        raise ValueError("the moves before the clock resets must be at least 1")
    moves = None if moves_text is None else int(moves_text)
    return Clock(moves, float(base_text), None if inc_text is None else float(inc_text))
