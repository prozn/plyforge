"""Reading the PGN fastchess writes, as the worker, the instance and the tests do.

Each game opens with its tag pairs, `Event` first. With `-events`, fastchess tags each
game `GameId` with the `pgn_game_id` its `game_finished` event carries, which joins a
game to its pair.
"""

import re

# The line each game opens with.
GAME_START = "[Event "
GAME_ID_TAG = re.compile(r'(?m)^\[GameId "(\d+)"\][ \t\r]*$')
_BEFORE_EACH_GAME = re.compile(r"(?m)^(?=\[Event )")


def games(pgn: str) -> list[str]:
    """Each game of `pgn`, whole and in order, ending with a newline."""
    return [
        game if game.endswith("\n") else game + "\n"
        for game in _BEFORE_EACH_GAME.split(pgn)
        if game.startswith(GAME_START)
    ]


def game_id(game: str) -> int | None:
    """A game's `GameId` tag, or None if it has none."""
    match = GAME_ID_TAG.search(game)
    return None if match is None else int(match[1])


def game_ids(pgn: str) -> list[int]:
    """The `GameId` of each game in `pgn` that has one, in order."""
    return [found for found in map(game_id, games(pgn)) if found is not None]
