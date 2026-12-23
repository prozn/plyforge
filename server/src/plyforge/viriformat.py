"""Reading viriformat, the format of Training data.

A stream is one game after another, with no file header. Each game is a 32-byte
marlinformat header for the position it starts from, then a move and its score for every
position, then four zero bytes. The layout is in `docs/research/nnue-datagen.md`; the
format's own specification is the README of https://github.com/cosmobobak/viriformat.

`count` checks that structure, not the chess: whether the moves are legal is up to the
engine that wrote them. The specification reserves records with no occupied square for
extensions. It lists none so far, and version 3.0.0 of its author's crate doesn't skip
them, so they are rejected as impossible headers.
"""

import struct
from collections import Counter
from dataclasses import dataclass
from typing import IO

# The starting position: the occupied squares as a bitboard (a1 is bit 0, h8 bit 63), a
# 4-bit piece for each in that order, the side to move with the en passant square, the
# halfmove clock, the move number, a score, the game's result and a spare byte. The
# format lets writers leave the clock, move number and score at zero, so they go unchecked.
_HEADER = struct.Struct("<Q16sBBHhBB")
_MAX_PIECES = 32
# A piece is its type, with the high bit set for Black. A rook that may still castle
# is 6, one past the king.
_BLACK = 8
_PAWN = 0
_KING = 5
_LAST_TYPE = 6
_BACK_RANKS = 0xFF000000000000FF
# The side to move is the high bit, set for Black, and the rest is the en passant square,
# or 64 for none. White captures on the sixth rank and Black on the third.
_BLACK_TO_MOVE = 0x80
_NO_EN_PASSANT = 64
_SIDE_AND_EN_PASSANT = frozenset(
    {_NO_EN_PASSANT, *range(40, 48)}
    | {_BLACK_TO_MOVE | square for square in (_NO_EN_PASSANT, *range(16, 24))}
)
# A black win, a draw and a white win.
_RESULTS = range(3)
# A move, zero for none, and the white-relative score of the position it was played in.
_RECORD = struct.Struct("<Hh")
_TERMINATOR = bytes(_RECORD.size)


class ViriformatError(Exception):
    """The stream is not whole, well-formed viriformat. The message says why."""


@dataclass(frozen=True)
class Counts:
    """What a stream of viriformat holds."""

    games: int
    positions: int


def count(stream: IO[bytes]) -> Counts:
    """The games and positions in `stream`, read to its end a few bytes at a time.

    Raises ViriformatError for anything but one or more whole games. `stream` must be
    buffered, as files opened with `open` are: a read that falls short is taken as the
    end. Blocking: call it outside the event loop.
    """
    games = positions = 0
    while header := stream.read(_HEADER.size):
        if len(header) < _HEADER.size:
            if games:
                raise ViriformatError(
                    f"Game {games} is followed by {len(header)} trailing bytes, too few for"
                    " another game."
                )
            raise ViriformatError("Game 1 ends partway through its header.")
        games += 1
        if problem := _header_problem(header):
            raise ViriformatError(f"Game {games} has an impossible header: {problem}.")
        positions += _count_moves(stream, games)
    if not games:
        raise ViriformatError("The file is empty.")
    return Counts(games, positions)


def _header_problem(header: bytes) -> str | None:
    """Why `header` is no position a game started from, or None if it may be one."""
    occupancy, packed, side_and_en_passant, _, _, _, result, _ = _HEADER.unpack(header)
    if problem := _pieces_problem(occupancy, int.from_bytes(packed, "little")):
        return problem
    if side_and_en_passant not in _SIDE_AND_EN_PASSANT:
        return f"its side to move and en passant byte is {side_and_en_passant:#04x}"
    if result not in _RESULTS:
        return f"its result is {result}, not 0, 1 or 2"
    return None


def _pieces_problem(occupancy: int, pieces: int) -> str | None:
    """Why `pieces`, 4 bits each from the lowest, can't stand on the squares of
    `occupancy`, or None if they can."""
    occupied = occupancy.bit_count()
    if not 1 <= occupied <= _MAX_PIECES:
        return f"{occupied} squares are occupied, not 1 to {_MAX_PIECES}"
    # Writers leave the entries past the last piece at zero.
    if pieces >> 4 * occupied:
        return "it lists more pieces than occupied squares"
    kings: Counter[int] = Counter()
    while occupancy:
        square = occupancy & -occupancy
        occupancy ^= square
        colour, kind = pieces & _BLACK, pieces & ~_BLACK & 0xF
        pieces >>= 4
        if kind > _LAST_TYPE:
            return f"{kind} is no piece"
        if kind == _PAWN and square & _BACK_RANKS:
            return "a pawn stands on its first or last rank"
        if kind == _KING:
            kings[colour] += 1
    for colour, name in ((0, "White"), (_BLACK, "Black")):
        if kings[colour] != 1:
            return f"{name} has {kings[colour]} kings"
    return None


def _count_moves(stream: IO[bytes], game: int) -> int:
    """The number of moves up to the terminator of the game numbered `game`."""
    moves = 0
    while (record := stream.read(_RECORD.size)) != _TERMINATOR:
        if not record:
            raise ViriformatError(f"Game {game} has no terminator.")
        if len(record) < _RECORD.size:
            raise ViriformatError(f"Game {game} ends partway through a move.")
        move, _ = _RECORD.unpack(record)
        if move == 0:
            raise ViriformatError(
                f"Game {game} has a null move with a score, which is neither a move nor"
                " the terminator."
            )
        moves += 1
    return moves
