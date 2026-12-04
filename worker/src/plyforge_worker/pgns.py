"""The PGN a Batch uploads: the games fastchess wrote for the pairs it reported.

fastchess writes each game to its `-pgnout` file as the game ends, tagged `GameId`
with the game's `pgn_game_id` in the `-events` stream, so a game is joined to its pair
by that tag. Games of a pair left half-played, which the report leaves out, are left
out of the upload too.
"""

import re

# Each game opens with its tag pairs, `Event` first.
_GAME_START = re.compile(r"(?m)^(?=\[Event )")
_GAME_ID = re.compile(r'(?m)^\[GameId "(\d+)"\]\s*$')


def kept_games(pgn: str, wanted: set[int]) -> str:
    """The games of `pgn` whose `GameId` is in `wanted`, whole and in their order."""
    kept = []
    for game in _GAME_START.split(pgn):
        match = _GAME_ID.search(game)
        if match is not None and int(match[1]) in wanted:
            kept.append(game if game.endswith("\n") else game + "\n")
    return "".join(kept)
