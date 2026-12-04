"""Which games of a fastchess PGN a Batch uploads: those of the pairs it reported."""

import json
import re

from fake_fastchess import SIX_PAIRS_PGN

from plyforge_worker.games import PairTally
from plyforge_worker.pgns import kept_games

RECORDED_PGN = SIX_PAIRS_PGN.with_suffix(".pgn").read_text()


def game_ids(pgn: str) -> list[int]:
    return [int(m) for m in re.findall(r'(?m)^\[GameId "(\d+)"\]$', pgn)]


def test_only_the_wanted_games_are_kept_whole_in_the_order_fastchess_wrote_them() -> None:
    # fastchess wrote game 11 before game 10.
    kept = kept_games(RECORDED_PGN, {10, 11, 1})

    assert game_ids(kept) == [1, 11, 10]
    assert kept.count("[Event ") == 3  # noqa: PLR2004  # one per game
    assert kept.rstrip().endswith("1/2-1/2")
    assert kept_games(RECORDED_PGN, set()) == ""


def test_a_tally_names_the_games_of_its_finished_pairs_only() -> None:
    tally = PairTally(pair_start=40)
    events = [
        json.loads(line)
        for line in SIX_PAIRS_PGN.read_text().splitlines()
        if line[:9] == '{"event":'
    ]
    finished = 0
    for event in events:
        tally.feed(event)
        finished += event["event"] == "game_finished"
        if finished == 9:  # noqa: PLR2004  # games 1-9: rounds 1-4 whole, round 5 half
            break

    assert tally.finished == {40, 41, 42, 43}
    assert tally.pgn_games == {1, 2, 3, 4, 5, 6, 7, 8}
