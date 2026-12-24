"""The viriformat reader, at its interface: recorded Training data in, counts or the
reason it is rejected out. `data/viriformat/README.md` says where the recordings came from.
"""

import io
from pathlib import Path

import pytest
from test_book_intake import peak_memory

from plyforge import viriformat
from plyforge.viriformat import Counts, ViriformatError

DATA = Path(__file__).with_name("data") / "viriformat"
# What mudskipper reported as it wrote each recording.
RECORDINGS = {
    "mudskipper-1-game.vf": Counts(games=1, positions=137),
    "mudskipper-3-games.vf": Counts(games=3, positions=484),
}

ONE_GAME = (DATA / "mudskipper-1-game.vf").read_bytes()
THREE_GAMES = (DATA / "mudskipper-3-games.vf").read_bytes()


@pytest.mark.parametrize("name", list(RECORDINGS))
def test_a_recording_is_counted(name: str) -> None:
    with (DATA / name).open("rb") as stream:
        assert viriformat.count(stream) == RECORDINGS[name]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        pytest.param(b"", "The file is empty.", id="empty"),
        pytest.param(ONE_GAME[:20], "Game 1 ends partway through its header.", id="torn header"),
        pytest.param(THREE_GAMES[:-6], "Game 3 ends partway through a move.", id="torn move"),
        # All but its last byte: the terminator is torn as a move would be.
        pytest.param(THREE_GAMES[:-1], "Game 3 ends partway through a move.", id="torn terminator"),
        pytest.param(THREE_GAMES[:-4], "Game 3 has no terminator.", id="no terminator"),
        pytest.param(
            THREE_GAMES[:-2] + b"\x01\x00",
            "Game 3 has a null move with a score, which is neither a move nor the terminator.",
            id="bad terminator",
        ),
        pytest.param(
            THREE_GAMES + bytes(4),
            "Game 3 is followed by 4 trailing bytes, too few for another game.",
            id="trailing bytes",
        ),
    ],
)
def test_a_stream_that_does_not_end_with_a_whole_game_is_rejected(
    content: bytes, reason: str
) -> None:
    with pytest.raises(ViriformatError) as rejected:
        viriformat.count(io.BytesIO(content))

    assert str(rejected.value) == reason


def patched(content: bytes, offset: int, replacement: bytes) -> bytes:
    """`content` with the bytes from `offset` on replaced."""
    return content[:offset] + replacement + content[offset + len(replacement) :]


# The recorded game starts from
# rnbqkb1r/p2pppp1/5n2/1Pp4p/5P1P/5N2/1PPPP1P1/RNBQKB1R b KQkq - 0 5, so its 31 pieces
# open with the rook on a1 and the knight on b1 in byte 8, and bytes 10 and 22 hold the
# kings in their low halves.
@pytest.mark.parametrize(
    ("offset", "replacement", "problem"),
    [
        # As zeros after the last game read, and viriformat's reserved extension records.
        pytest.param(0, bytes(8), "0 squares are occupied, not 1 to 32", id="no squares"),
        pytest.param(0, b"\xff" * 8, "64 squares are occupied, not 1 to 32", id="too many squares"),
        pytest.param(
            0, b"\xbe", "it lists more pieces than occupied squares", id="more pieces than squares"
        ),
        # With g8 occupied too, h8's rook moves there and leaves h8 a zero: a white pawn.
        pytest.param(
            7, b"\xff", "a pawn stands on its first or last rank", id="more squares than pieces"
        ),
        pytest.param(8, b"\x10", "a pawn stands on its first or last rank", id="pawn on a1"),
        pytest.param(8, b"\x76", "7 is no piece", id="unknown piece"),
        pytest.param(10, b"\x24", "White has 0 kings", id="no white king"),
        pytest.param(10, b"\x55", "White has 2 kings", id="two white kings"),
        pytest.param(22, b"\xa9", "Black has 0 kings", id="no black king"),
        pytest.param(
            24, b"\xc1", "its side to move and en passant byte is 0xc1", id="no such square"
        ),
        # e6 with Black to move, where only White could capture.
        pytest.param(
            24, b"\xac", "its side to move and en passant byte is 0xac", id="wrong side to move"
        ),
        pytest.param(30, b"\x03", "its result is 3, not 0, 1 or 2", id="bad result"),
    ],
)
def test_an_impossible_header_is_rejected(offset: int, replacement: bytes, problem: str) -> None:
    second_game = patched(ONE_GAME, offset, replacement)

    with pytest.raises(ViriformatError) as rejected:
        viriformat.count(io.BytesIO(ONE_GAME + second_game))

    assert str(rejected.value) == f"Game 2 has an impossible header: {problem}."


@pytest.mark.parametrize("byte", [0x2C, 0x80 | 0x14], ids=["e6, White to move", "e3, Black"])
def test_an_en_passant_square_the_side_to_move_could_capture_on_is_accepted(byte: int) -> None:
    content = patched(ONE_GAME, 24, bytes([byte]))

    assert viriformat.count(io.BytesIO(content)).games == 1


@pytest.mark.parametrize("result", [0, 1, 2], ids=["black win", "draw", "white win"])
def test_every_game_result_is_accepted(result: int) -> None:
    content = patched(ONE_GAME, 30, bytes([result]))

    assert viriformat.count(io.BytesIO(content)).games == 1


def test_a_long_stream_is_never_held_in_memory(tmp_path: Path) -> None:
    path = tmp_path / "long.vf"
    path.write_bytes(ONE_GAME * 1000)

    with path.open("rb") as stream, peak_memory() as peak:
        counts = viriformat.count(stream)

    assert counts == Counts(games=1000, positions=137_000)
    assert peak.bytes < path.stat().st_size / 4
