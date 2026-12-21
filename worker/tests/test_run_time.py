"""How a fastchess run's slot time is split between games and idling, from its events.

The worker's scenario tests check the logged line for whole runs. These check the runs
cut short, whose timing a scenario can't pin down: how far a stopped run got depends on
when the stop arrives.
"""

import pytest

from plyforge_worker.games import RunTime


def started(game: int) -> dict[str, object]:
    return {"event": "game_started", "game": game, "round": 1, "white": "dev"}


def finished(game: int) -> dict[str, object]:
    return {"event": "game_finished", "game": game, "result": "1-0"}


# (events with the time each arrived, end time, slots, idle share)
CASES = {
    "whole run": (
        [(1, started(1)), (2, started(2)), (5, finished(1)), (8, finished(2))],
        10,
        2,
        0.5,
    ),
    "stopped mid-game counts the game up to the end": (
        [(0, started(1)), (0, started(2)), (4, finished(1))],
        8,
        2,
        0.25,
    ),
    "a game with no result still took its time": (
        [(0, started(1)), (6, {"event": "game_finished", "game": 1, "result": "*"})],
        6,
        1,
        0.0,
    ),
    "a finish for a game it never saw start is ignored": ([(3, finished(9))], 4, 1, 1.0),
    "no game played": ([], 3, 4, 1.0),
    "a run that took no time": ([], 0, 2, None),
}


@pytest.mark.parametrize(("events", "end", "slots", "idle"), CASES.values(), ids=CASES.keys())
def test_idle_share(
    events: list[tuple[float, dict[str, object]]], end: float, slots: int, idle: float | None
) -> None:
    timing = RunTime(started=0)
    for now, event in events:
        timing.feed(event, now)
    timing.end(end)
    assert timing.idle(slots) == idle
