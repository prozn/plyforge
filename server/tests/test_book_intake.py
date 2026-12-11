"""Checking a Book's file: decompressed, checked, counted and hashed by `take_in`.

`test_books` adds Books through the instance; these cases cover the many shapes a
file can take, which need no instance.
"""

import contextlib
import gzip
import hashlib
import io
import struct
import tracemalloc
import zipfile
from compression import zstd
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from test_books import COMPRESSIONS, EPD, EPD_POSITIONS, MB, PGN, START, epd_of, zipped

from plyforge.books import BookError, BookTooLarge, Intake, take_in

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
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


def staged(tmp_path: Path) -> list[Path]:
    """What a refused Book left in the staging directory: nothing, if all is well."""
    return list(staging(tmp_path).iterdir())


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

    assert staged(tmp_path) == []


@dataclass
class Peak:
    """The most memory Python allocated in a block, in bytes, once the block is done."""

    bytes: int = 0


@contextlib.contextmanager
def peak_memory() -> Generator[Peak]:
    peak = Peak()
    tracemalloc.start()
    try:
        yield peak
        peak.bytes = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_line_longer_than_a_megabyte_is_refused(tmp_path: Path) -> None:
    """Its words are run through the checks a line at a time, so a line is held whole:
    one as long as the cap would be held in memory before the cap is reached."""
    content = b'[Event "?"]\n1. e4 {' + b"a" * (2 * MB) + b"} *\n"

    with pytest.raises(BookError, match=r"^Line 2 is longer than 1 MB\.$"):
        take(tmp_path, content)

    assert staged(tmp_path) == []


def test_a_line_that_never_ends_is_refused_before_it_is_held(tmp_path: Path) -> None:
    content = gzip.compress(b'[Event "?"]\n1. e4 {' + b"a" * (32 * MB))

    with peak_memory() as peak, pytest.raises(BookError, match=r"^Line 2 is longer"):
        take(tmp_path, content)

    # A chunk of 1 MB and a line of up to 1 MB, not the 32 MB line.
    assert peak.bytes < 8 * MB
    assert staged(tmp_path) == []


def test_a_line_of_exactly_a_megabyte_is_kept(tmp_path: Path) -> None:
    """Even when the CR of its CRLF is the last byte of a chunk, held back in case an LF
    follows."""
    escaped = b"%" + b"x" * (MB - 3) + b"\n"
    line = b"1. e4 {" + b"a" * (MB - 10) + b"} *"
    assert (len(escaped + line), len(line)) == (2 * MB - 1, MB)

    assert take(tmp_path, escaped + line + b"\r\n").positions == 1


@pytest.mark.parametrize(
    ("content", "line"),
    [
        (b'[Event "Open\x00ings"]\n\n1. e4 *\n', 1),
        (b'[Event "?"]\n\n1. e4 {a \x1b[31m comment} *\n', 3),
        (EPD + START.replace(b" -\n", b' - c0 "\x07";\n'), 4),
        (EPD + b"\x1a", 4),
        (b'[Event "?"]\n\n1. e4 \x7f *\n', 3),
    ],
    ids=["NUL in a tag", "escape in a comment", "bell in an opcode", "DOS end of file", "DEL"],
)
def test_control_bytes_other_than_tab_cr_and_lf_are_refused(
    tmp_path: Path, content: bytes, line: int
) -> None:
    """They would reach fastchess on the workers inside comments, tags and opcodes."""
    with pytest.raises(BookError, match=rf"^Line {line} has a control byte, \\x[0-9a-f]{{2}}\.$"):
        take(tmp_path, content)

    assert staged(tmp_path) == []


def test_tabs_and_bytes_beyond_ascii_are_kept(tmp_path: Path) -> None:
    """A tab separates fields as a space does, and names may be UTF-8."""
    content = b'[White\t"J\xc3\xb6rg \xc5\x81\xc3\xb3d\xc5\xba"]\n\n1. e4\te5 {\xe2\x80\xa6} *\n'

    intake = take(tmp_path, content)

    assert (intake.positions, intake.path.read_bytes()) == (1, content)


def test_blank_lines_before_the_first_position_are_not_held(tmp_path: Path) -> None:
    """Which format a Book is waits for its first line that is not blank; the blank
    lines before it cost no memory however many there are."""
    content = gzip.compress(b"\n" * MB + EPD)

    with peak_memory() as peak:
        intake = take(tmp_path, content)

    assert intake.positions == EPD_POSITIONS
    # A few chunks of 1 MB, not a record of each of the million lines.
    assert peak.bytes < 8 * MB


@pytest.mark.parametrize(
    "method",
    [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA, zipfile.ZIP_ZSTANDARD],
    ids=["bzip2", "lzma", "zstandard"],
)
def test_a_zip_member_compressed_with_more_than_deflate_is_refused(
    tmp_path: Path, method: int
) -> None:
    """These may take far more memory to decompress than the Book they hold."""
    with pytest.raises(BookError, match=r"^A ZIP Book is stored or compressed with Deflate"):
        take(tmp_path, zipped(EPD, method=method))

    assert staged(tmp_path) == []
    assert take(tmp_path, zipped(EPD, method=zipfile.ZIP_STORED)).positions == EPD_POSITIONS


def test_an_encrypted_zip_member_is_refused(tmp_path: Path) -> None:
    archive = bytearray(zipped(EPD))
    # zipfile writes no encrypted archives: mark this one so, in its central directory.
    directory = archive.index(b"PK\x01\x02")
    archive[directory + 8] |= 0x1

    with pytest.raises(BookError, match=r"^A ZIP Book may not be encrypted\.$"):
        take(tmp_path, bytes(archive))

    assert staged(tmp_path) == []


def zip_of_many_entries(entries: int) -> bytes:
    """A ZIP archive whose central directory lists its one file `entries` times."""
    archive = zipped(EPD)
    directory = archive.index(b"PK\x01\x02")
    end = archive.index(b"PK\x05\x06")
    listing = archive[directory:end] * entries
    # The end record's entry counts and the directory's size; zipfile reads by size.
    end_record = archive[end : end + 8] + struct.pack(
        "<2H2LH", 0xFFFF, 0xFFFF, len(listing), directory, 0
    )
    return archive[:directory] + listing + end_record


def test_a_zip_with_a_huge_number_of_entries_is_refused_before_they_are_read(
    tmp_path: Path,
) -> None:
    """zipfile reads the whole central directory, and makes an object of each entry,
    before the Book's one file can be told apart."""
    content = zip_of_many_entries(100_000)

    with (
        peak_memory() as peak,
        pytest.raises(BookError, match=r"^A ZIP Book lists too many entries\.$"),
    ):
        take(tmp_path, content)

    assert peak.bytes < 4 * MB
    assert staged(tmp_path) == []


def zip_with(*others: str) -> bytes:
    """A ZIP archive of `book.epd` and an empty entry under each of `others`."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("book.epd", EPD)
        for name in others:
            archive.writestr(name, b"")
    return buffer.getvalue()


def test_a_zip_padded_with_entries_that_are_no_book_is_refused(tmp_path: Path) -> None:
    """Folders and macOS's metadata are passed over in looking for the Book, but each
    still costs an object; a central directory under the bound holds thousands."""
    folders = [f"folder {number}/" for number in range(64)]

    with pytest.raises(BookError, match=r"^A ZIP Book lists too many entries\.$"):
        take(tmp_path, zip_with(*folders))

    assert staged(tmp_path) == []


def test_a_zip_made_by_the_macos_finder_is_accepted(tmp_path: Path) -> None:
    """It adds a folder of metadata beside the Book, with an entry of its own."""
    content = zip_with("__MACOSX/", "__MACOSX/._book.epd")

    assert take(tmp_path, content).positions == EPD_POSITIONS


def test_a_zstandard_book_opening_with_a_skippable_frame_is_accepted(tmp_path: Path) -> None:
    """pzstd, zstd's parallel compressor, writes the size of each frame in a skippable
    frame before it."""
    frame = zstd.compress(EPD)
    skippable = struct.pack("<3L", 0x184D2A50, 4, len(frame))

    intake = take(tmp_path, skippable + frame)

    assert (intake.sha256, intake.positions) == (hashlib.sha256(EPD).hexdigest(), EPD_POSITIONS)


def zstd_with_window(window_log: int, content: bytes = EPD) -> bytes:
    """`content` as a Zstandard frame that needs a window of 2**`window_log` bytes to
    decode. Streamed, so the frame has no content size to shrink the window to."""
    compressor = zstd.ZstdCompressor(options={zstd.CompressionParameter.window_log: window_log})
    return compressor.compress(content) + compressor.flush()


def test_a_zstandard_frame_needing_a_window_over_8_mb_is_refused(tmp_path: Path) -> None:
    """The decoder allocates the window the frame declares. 8 MB is what the format
    asks every decoder to manage, and what levels up to 19 make without --long."""
    with pytest.raises(BookError, match=r"^The file could not be decompressed"):
        take(tmp_path, zstd_with_window(24))

    assert staged(tmp_path) == []
    assert take(tmp_path, zstd_with_window(23)).positions == EPD_POSITIONS


@pytest.mark.parametrize(
    "content",
    [b"", b"\n\n\r\n", gzip.compress(b""), b'[Event "?"]\n[Site "?"]\n'],
    ids=["nothing", "blank lines", "empty gzip", "tags only"],
)
def test_an_empty_book_is_refused(tmp_path: Path, content: bytes) -> None:
    with pytest.raises(BookError, match=r"^The Book has no positions\.$"):
        take(tmp_path, content)

    assert staged(tmp_path) == []


@pytest.mark.parametrize("compression", list(COMPRESSORS))
def test_a_book_larger_than_the_cap_uncompressed_is_refused(
    tmp_path: Path, compression: str
) -> None:
    compress = COMPRESSORS[compression]
    content = epd_of(MB + 1)

    with pytest.raises(BookTooLarge):
        take(tmp_path, compress(content), cap=MB)

    assert staged(tmp_path) == []
    under_the_cap = content[: MB - MB % len(START)]
    assert take(tmp_path, compress(under_the_cap), cap=MB).size == len(under_the_cap)
