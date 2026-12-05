"""A test's time control, as the instance stores it and sends it to workers.

It takes one of four forms:

- a fastchess clock, `[moves/]seconds[+increment]`, such as `10+0.1` or `40/60`;
- `MT=<ms>`, a fixed movetime in milliseconds;
- `N=<nodes>`, a fixed number of nodes a move;
- `D=<depth>`, a fixed depth a move.
"""

import re
from dataclasses import dataclass

# Groups: moves, seconds and increment of a clock; then the prefix and number of a
# fixed limit. No named groups: the API schema publishes the pattern, and JSON Schema
# patterns are ECMAScript regexes.
TIME_CONTROL = re.compile(
    r"^(?:(?:(\d+)/)?(\d+(?:\.\d+)?)(?:\+(\d+(?:\.\d+)?))?|(MT|N|D)=([1-9]\d*))$"
)
# The most milliseconds or nodes fastchess reads: it parses both as signed 64-bit.
MAX_FIXED_VALUE = 2**63 - 1


@dataclass(frozen=True)
class Clock:
    """The moves before the clock resets, the base seconds and the increment, with the
    moves and increment None when the time control leaves them out."""

    moves: int | None
    base: float
    increment: float | None


@dataclass(frozen=True)
class Movetime:
    ms: int


@dataclass(frozen=True)
class Nodes:
    nodes: int


@dataclass(frozen=True)
class Depth:
    depth: int


type TimeControl = Clock | Movetime | Nodes | Depth


def parse_time_control(tc: str) -> TimeControl:
    """`tc` as one of its four forms. A clock's moves before it resets are at least one;
    a movetime, nodes or depth is a whole number from one, and a movetime or nodes at
    most `MAX_FIXED_VALUE`."""
    match = TIME_CONTROL.match(tc)
    if match is None:
        raise ValueError(
            f"not a time control: {tc}. Give a clock such as 10+0.1 or 40/60, "
            "or MT=<ms>, N=<nodes> or D=<depth>"
        )
    moves_text, base_text, inc_text, prefix, value_text = match.groups()
    if prefix is not None:
        value = int(value_text)
        if prefix != "D" and value > MAX_FIXED_VALUE:
            raise ValueError(f"{prefix}= must be at most {MAX_FIXED_VALUE}")
        return {"MT": Movetime, "N": Nodes, "D": Depth}[prefix](value)
    if moves_text is not None and int(moves_text) == 0:
        raise ValueError("the moves before the clock resets must be at least 1")
    moves = None if moves_text is None else int(moves_text)
    return Clock(moves, float(base_text), None if inc_text is None else float(inc_text))
