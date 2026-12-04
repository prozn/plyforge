"""The PGN a Batch uploads: the games fastchess wrote for the pairs it reported.

fastchess writes each game to its `-pgnout` file as the game ends, tagged `GameId`
with the game's `pgn_game_id` in the `-events` stream, so a game is joined to its pair
by that tag. Games of a pair left half-played, which the report leaves out, are left
out of the upload too.
"""

from plyforge_protocol.pgn import game_id, games


def kept_games(pgn: str, wanted: set[int]) -> str:
    """The games of `pgn` whose `GameId` is in `wanted`, whole and in their order."""
    return "".join(game for game in games(pgn) if game_id(game) in wanted)
