"""A test's time control: what both sides play every move at, a clock, movetime, nodes
or depth (`plyforge_protocol.time_control` parses the forms). Here is what the instance
makes of one: whether a test may have it, how a worker's speed scales it and about how
long a game pair takes at it."""

from fractions import Fraction

from plyforge_protocol.time_control import (
    MAX_FIXED_VALUE,
    Clock,
    Depth,
    Movetime,
    Nodes,
    parse_time_control,
)

# Moves each side is assumed to play in a game, to estimate how long a game takes.
MOVES_PER_SIDE = 60
# The deepest fixed depth a test may search.
MAX_DEPTH = 255
# The nominal time a fixed depth takes a move: no speed predicts it, so a guess.
DEPTH_SECONDS_PER_MOVE = 1
# The nominal time of a pair at a stored time control that gives no time at all, from
# before time controls were checked: enough not to stop the scheduler.
NO_TIME_PAIR_SECONDS = 1.0


def _clock_seconds_per_side(clock: Clock) -> float:
    """The clock time one side has over `MOVES_PER_SIDE` moves."""
    inc = clock.increment or 0
    periods = MOVES_PER_SIDE / clock.moves if clock.moves else 1
    return clock.base * periods + inc * MOVES_PER_SIDE


def checked_time_control(tc: str) -> str:
    """`tc`, once it parses and gives the engines something to search."""
    parsed = parse_time_control(tc)
    match parsed:
        case Clock() if _clock_seconds_per_side(parsed) <= 0:
            raise ValueError("the time control must give some time or an increment")
        case Depth(depth=depth) if depth > MAX_DEPTH:
            raise ValueError(f"the depth must be at most {MAX_DEPTH}")
        case _:
            return tc


def plays_on_time(tc: str) -> bool:
    """Whether `tc` is played on time, a clock or a movetime: then the NPS factor scales
    it, a worker over the factor limit is too slow for it, and time forfeits count. A
    fixed number of nodes or depth searches the same whatever the worker's speed."""
    return isinstance(parse_time_control(tc), Clock | Movetime)


def pair_seconds(tc: str, reference_nps: float) -> float:
    """About how long one game pair takes at `reference_nps`, with each side playing
    `MOVES_PER_SIDE` moves: using its whole clock, its movetime on every move, its nodes
    at `reference_nps`, or `DEPTH_SECONDS_PER_MOVE` at a fixed depth."""
    match parse_time_control(tc):
        case Clock() as clock:
            per_side = _clock_seconds_per_side(clock)
        case Movetime(ms=ms):
            per_side = ms * MOVES_PER_SIDE / 1000
        case Nodes(nodes=nodes):
            per_side = nodes * MOVES_PER_SIDE / reference_nps
        case Depth():
            per_side = DEPTH_SECONDS_PER_MOVE * MOVES_PER_SIDE
    return 2 * 2 * per_side  # two sides, two games


def planned_pair_seconds(tc: str, reference_nps: float) -> float:
    """`pair_seconds`, the nominal pace Batches are sized and tests paced from. A test
    stored before time controls were checked may give no time at all, and takes
    `NO_TIME_PAIR_SECONDS` rather than an infinite pace."""
    seconds = pair_seconds(tc, reference_nps)
    return seconds if seconds > 0 else NO_TIME_PAIR_SECONDS


def _seconds(value: float) -> str:
    """Seconds to the millisecond, without trailing zeros: `20`, `0.2`, `7.125`."""
    return f"{value:.3f}".rstrip("0").rstrip(".")


def scaled_time_control(tc: str, factor: float) -> str:
    """`tc` as a worker plays it so its engines search as many nodes as at Reference
    NPS: a clock's base time and increment, or a movetime, multiplied by `factor`. A
    movetime keeps to the whole millisecond, from one to the `MAX_FIXED_VALUE` fastchess
    reads. A clock's moves before it resets, nodes and depth stay as they are."""
    match parse_time_control(tc):
        case Clock(moves=moves, base=base, increment=increment):
            scaled = _seconds(base * factor)
            if moves is not None:
                scaled = f"{moves}/{scaled}"
            if increment is not None:
                scaled += f"+{_seconds(increment * factor)}"
            return scaled
        case Movetime(ms=ms):
            # Exact, so a movetime of many digits keeps them all.
            return f"MT={min(MAX_FIXED_VALUE, max(1, round(ms * Fraction(factor))))}"
        case Nodes() | Depth():
            return tc
