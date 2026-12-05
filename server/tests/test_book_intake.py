"""Checking a Book's file: decompressed, checked, counted and hashed by `take_in`.

`test_books` adds Books through the instance; these cases cover the many shapes a
file can take, which need no instance.
"""

import gzip
import hashlib
from compression import zstd
from typing import TYPE_CHECKING

import pytest
from test_books import COMPRESSIONS, EPD, EPD_POSITIONS, MB, PGN, START, epd_of, zipped

from plyforge.books import BookError, BookTooLarge, Intake, take_in

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

# The cap on a Book's plain text a new instance starts with.
DEFAULT_CAP = 512 * MB
# Each compression a Book may arrive in, and none.
COMPRESSORS: dict[str, Callable[[bytes], bytes]] = {
    "plain": bytes,
    **{name: compress for name, (compress, _) in COMPRESSIONS.items()},
}


def take(tmp_path: Path, content: bytes, cap: int = DEFAULT_CAP) -> Intake:
    """`take_in` of a file holding `content`, staging in `tmp_path`."""
    raw = tmp_path / "raw"
    raw.write_bytes(content)
    return take_in(raw, staging(tmp_path), cap)


def staging(tmp_path: Path) -> Path:
    path = tmp_path / "staging"
    path.mkdir(exist_ok=True)
    return path


@pytest.mark.parametrize("compression", list(COMPRESSORS))
@pytest.mark.parametrize("kind", ["epd", "pgn"])
def test_a_book_is_staged_as_its_plain_text(tmp_path: Path, compression: str, kind: str) -> None:
    content, positions = (EPD, EPD_POSITIONS) if kind == "epd" else (PGN, 2)

    intake = take(tmp_path, COMPRESSORS[compression](content))

    assert (intake.sha256, intake.format, intake.positions, intake.size) == (
        hashlib.sha256(content).hexdigest(),
        kind,
        positions,
        len(content),
    )
    assert intake.path.read_bytes() == content


@pytest.mark.parametrize("compression", ["plain", "gzip"])
def test_a_byte_order_mark_is_left_out_of_the_staged_book(tmp_path: Path, compression: str) -> None:
    """fastchess reads a byte order mark as part of the first position, so the Book is
    staged, hashed and counted without it: the same Book as one that never had it."""
    intake = take(tmp_path, COMPRESSORS[compression](b"\xef\xbb\xbf" + EPD))

    assert (intake.sha256, intake.size, intake.positions) == (
        hashlib.sha256(EPD).hexdigest(),
        len(EPD),
        EPD_POSITIONS,
    )
    assert intake.path.read_bytes() == EPD


@pytest.mark.parametrize(
    "prefix",
    [b"\xef\xbb\xbf", b"{Exported by a GUI}\n", b"; a header comment\n", b"%escaped line\n"],
    ids=["byte order mark", "brace comment", "rest-of-line comment", "escape"],
)
def test_a_pgn_book_may_open_with_a_byte_order_mark_or_a_comment(
    tmp_path: Path, prefix: bytes
) -> None:
    intake = take(tmp_path, prefix + PGN)

    assert (intake.format, intake.positions) == ("pgn", 2)


INVALID = {
    "not chess": b"hello world\n",
    "seven ranks": b"rnbqkbnr/pppppppp/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -\n",
    "no black king": b"rnbq1bnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w - -\n",
    "bad side": b"rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR x KQkq -\n",
    "bad line later": EPD + b"rnbqkbnr/ppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -\n",
    "game without result": b'[Event "?"]\n\n1. e4 e5 2. Nf3\n',
    "not a move": b'[Event "?"]\n\n1. e4 hello *\n',
    "bad tag": b"[Event Openings]\n\n1. e4 *\n",
    "bad fen tag": b'[FEN "8/8/8/8/8/8/8/8 w - -"]\n\n1... e5 *\n',
    "corrupt gzip": gzip.compress(EPD)[:-12],
    "corrupt zstd": zstd.compress(EPD)[:-6],
    "zip of two files": zipped(EPD, "a.epd", "b.epd"),
    "line of spaces": EPD + b"   \n",
    "corrupt zip": b"PK\x03\x04" + b"\x00" * 64,
}


@pytest.mark.parametrize("case", list(INVALID))
def test_an_invalid_book_is_refused_and_leaves_nothing_staged(tmp_path: Path, case: str) -> None:
    with pytest.raises(BookError):
        take(tmp_path, INVALID[case])

    assert list(staging(tmp_path).iterdir()) == []


@pytest.mark.parametrize(
    "content",
    [b"", b"\n\n\r\n", gzip.compress(b""), b'[Event "?"]\n[Site "?"]\n'],
    ids=["nothing", "blank lines", "empty gzip", "tags only"],
)
def test_an_empty_book_is_refused(tmp_path: Path, content: bytes) -> None:
    with pytest.raises(BookError, match=r"^The Book has no positions\.$"):
        take(tmp_path, content)

    assert list(staging(tmp_path).iterdir()) == []


@pytest.mark.parametrize("compression", list(COMPRESSORS))
def test_a_book_larger_than_the_cap_uncompressed_is_refused(
    tmp_path: Path, compression: str
) -> None:
    compress = COMPRESSORS[compression]
    content = epd_of(MB + 1)

    with pytest.raises(BookTooLarge):
        take(tmp_path, compress(content), cap=MB)

    assert list(staging(tmp_path).iterdir()) == []
    under_the_cap = content[: MB - MB % len(START)]
    assert take(tmp_path, compress(under_the_cap), cap=MB).size == len(under_the_cap)
