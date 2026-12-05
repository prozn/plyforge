"""A test's time control: what both sides play every move at, a clock, movetime, nodes
or depth (`plyforge_protocol.time_control` parses the forms). Here is what the instance
makes of one: whether a test may have it, how a worker's speed scales it and about how
long a game pair takes at it."""

from plyforge_protocol.time_control import Clock, Fixed, FixedLimit, parse_time_control

# Moves each side is assumed to play in a game, to estimate how long a game takes.
MOVES_PER_SIDE = 60
# The deepest fixed depth a test may search.
MAX_DEPTH = 255
# The nominal time a fixed depth takes a move: no speed predicts it, so a guess.
DEPTH_SECONDS_PER_MOVE = 1.0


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
        case Fixed(limit=FixedLimit.DEPTH, value=depth) if depth > MAX_DEPTH:
            raise ValueError(f"the depth must be at most {MAX_DEPTH}")
        case _:
            return tc


def plays_on_time(tc: str) -> bool:
    """Whether `tc` is played on time, a clock or a movetime: then the NPS factor scales
    it, a worker over the factor limit is too slow for it, and time forfeits count. A
    fixed number of nodes or depth searches the same whatever the worker's speed."""
    parsed = parse_time_control(tc)
    return isinstance(parsed, Clock) or parsed.limit == FixedLimit.MOVETIME


def pair_seconds(tc: str, reference_nps: float) -> float:
    """About how long one game pair takes at `reference_nps`, with each side playing
    `MOVES_PER_SIDE` moves: using its whole clock, its movetime on every move, its nodes
    at `reference_nps`, or `DEPTH_SECONDS_PER_MOVE` at a fixed depth."""
    match parse_time_control(tc):
        case Clock() as clock:
            per_side = _clock_seconds_per_side(clock)
        case Fixed(limit=FixedLimit.MOVETIME, value=ms):
            per_side = ms / 1000 * MOVES_PER_SIDE
        case Fixed(limit=FixedLimit.NODES, value=nodes):
            per_side = nodes / reference_nps * MOVES_PER_SIDE
        case Fixed():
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
    match parse_time_control(tc):
        case Fixed(limit=FixedLimit.MOVETIME, value=ms):
            return f"MT={max(1, round(ms * factor))}"
        case Fixed():
            return tc
        case Clock(moves=moves, base=base, increment=increment):
            scaled = _seconds(base * factor)
            if moves is not None:
                scaled = f"{moves}/{scaled}"
            if increment is not None:
                scaled += f"+{_seconds(increment * factor)}"
            return scaled
