"""Book intake and storage.

Uploads come through `take_in`: it decompresses the file (plain,
gzip, ZIP or Zstandard, told apart by their first bytes), checks the EPD or PGN text
inside line by line, counts its playable positions and hashes it, without ever holding
it in memory. A byte order mark is left out, since fastchess would read it as part of
the first position. What an upload may make intake hold is bounded too, whatever the
cap: lines of at most 1 MB, ZIP archives stored or compressed with Deflate with a
small table of contents, and Zstandard frames with windows of at most 8 MB.

A `BookStore` keeps each Book's plain text under `/data/books`, named
by the full SHA-256 of that text, so equal Books share one file however they arrived.
"""

import contextlib
import gzip
import hashlib
import io
import re
import tempfile
import zipfile
from compression import zstd
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TYPE_CHECKING, Protocol

from pydantic import BaseModel, ConfigDict, JsonValue
from sqlalchemy import exists, select

from plyforge.file_store import MB, CappedWriter, FileStore, FileTooLarge
from plyforge.models import Book, BookFormat, BookState, BookVariant

if TYPE_CHECKING:
    from collections.abc import Generator
    from contextlib import AbstractAsyncContextManager

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.file_store import DiskUsage

_CHUNK = 1 << 20
_GZIP = b"\x1f\x8b"
_ZIP = b"PK\x03\x04"
_ZSTD = b"\x28\xb5\x2f\xfd"
# The first of the magic numbers of Zstandard's skippable frames, which decoders pass
# over; the last four bits may be anything.
_ZSTD_SKIPPABLE = 0x184D2A50
_BOM = b"\xef\xbb\xbf"
# The decoder allocates the window a Zstandard frame declares. The format asks every
# decoder to manage 8 MB, and zstd makes no more at levels up to 19 without --long.
_ZSTD_OPTIONS = {zstd.DecompressionParameter.window_log_max: 23}
# The ZIP compression methods a Book may use. The others, such as LZMA and BZIP2, may
# allocate far more memory than the Book holds before the cap is reached.
_ZIP_METHODS = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
_ZIP_ENCRYPTED = 0x1
# The most zipfile may read at once while it opens an archive: its central directory,
# or the last 64 KB, where it looks for the record that ends it.
_MAX_ZIP_READ = MB
# The most entries a ZIP Book may list. Folders and macOS's metadata are passed over
# in looking for its one file, and the Finder adds three entries at most.
_MAX_ZIP_ENTRIES = 64
_LINE_END = re.compile(rb"\r\n|\r|\n")
# The longest line a Book may have. A line is checked whole, so it is held whole; no
# EPD position or PGN line comes near this.
_MAX_LINE = MB
# ASCII control bytes but tab (CR and LF end lines): none belongs in a position or a
# game, and fastchess on the workers would read them. Bytes past ASCII are kept, as
# names may be UTF-8.
_CONTROL = re.compile(rb"[\x00-\x08\x0b-\x1f\x7f]")


class BookError(Exception):
    """The file is not a Book Plyforge can play from."""


class BookTooLarge(BookError, FileTooLarge):
    """The Book's plain text is larger than the instance allows."""


@dataclass(frozen=True)
class Intake:
    """A checked Book, staged at `path` until it is published or discarded."""

    path: Path
    sha256: str
    format: BookFormat
    positions: int
    size: int


class BookSnapshot(BaseModel):
    """A test's Book as it was when the test was created: what its Batches need to fetch
    the file and play from it."""

    model_config = ConfigDict(frozen=True)

    sha256: str
    name: str
    format: BookFormat
    variant: BookVariant
    # PGN only: how many plies of each game to play; None plays every move given.
    plies: int | None

    @classmethod
    def of(cls, book: Book) -> BookSnapshot:
        return cls(
            sha256=book.sha256,
            name=book.name,
            format=book.format,
            variant=book.variant,
            plies=book.plies,
        )

    @classmethod
    def stored(cls, value: dict[str, JsonValue]) -> BookSnapshot:
        """A snapshot as a test stores it."""
        return cls.model_validate(value)

    def to_stored(self) -> dict[str, JsonValue]:
        return self.model_dump(mode="json")


# --- Checking the text -------------------------------------------------------------

_PIECES = frozenset("pnbrqkPNBRQK")
_CASTLING = re.compile(r"^(-|[KQkqA-Ha-h]{1,4})$")
_EN_PASSANT = re.compile(r"^(-|[a-h][36])$")
_TAG = re.compile(r'^\[\s*[A-Za-z0-9_]+\s+"(?:[^"\\]|\\.)*"\s*\]$')
_FEN_TAG = re.compile(r'^\[\s*FEN\s+"((?:[^"\\]|\\.)*)"\s*\]$')
_RESULT = frozenset({"1-0", "0-1", "1/2-1/2", "*"})
# A move in SAN, as PGN writes it, with any check, mate or annotation suffix.
_SAN = re.compile(
    r"^(?:[NBRQK]?[a-h]?[1-8]?x?[a-h][1-8](?:=?[NBRQ])?|O-O(?:-O)?|0-0(?:-0)?|--)"
    r"[+#]?[!?]{0,2}$"
)
_MOVE_NUMBER = re.compile(r"^\d+\.+")
_NAG = re.compile(r"^\$\d+$")
# The words of movetext: comment and variation brackets, and the rest up to a space.
_WORD = re.compile(r"\{|\}|\(|\)|;|[^\s{}();]+")


def _fen_problem(fen: str) -> str | None:
    """Why the first four fields of `fen` are no position to start a game from, or
    None if they are one."""
    fields = fen.split()
    if len(fields) < 4:  # noqa: PLR2004  # placement, side, castling and en passant
        return "a position needs its placement, side to move, castling and en passant"
    placement, side, castling, en_passant = fields[:4]
    checks = (
        (side in {"w", "b"}, f"{side!r} is no side to move"),
        (bool(_CASTLING.match(castling)), f"{castling!r} are no castling rights"),
        (bool(_EN_PASSANT.match(en_passant)), f"{en_passant!r} is no en passant square"),
    )
    return _placement_problem(placement) or next(
        (problem for passed, problem in checks if not passed), None
    )


def _placement_problem(placement: str) -> str | None:
    ranks = placement.split("/")
    if len(ranks) != 8:  # noqa: PLR2004  # a board has eight ranks
        return f"{placement!r} does not have eight ranks"
    for rank in ranks:
        width = 0
        for square in rank:
            if square in _PIECES:
                width += 1
            elif square in "12345678":
                width += int(square)
            else:
                return f"{placement!r} has {square!r}, which is no piece"
        if width != 8:  # noqa: PLR2004  # a rank has eight files
            return f"{placement!r} has a rank of {width} squares"
    if placement.count("K") != 1 or placement.count("k") != 1:
        return f"{placement!r} needs one king of each colour"
    return None


class _Readable(Protocol):
    def read(self, size: int = -1, /) -> bytes: ...


class _Reader(Protocol):
    format: BookFormat
    positions: int

    def line(self, number: int, text: str) -> None: ...

    def end(self) -> None: ...


class _Epd:
    """One position per line. Empty lines are skipped, as fastchess skips them; a line
    of spaces would be a position to fastchess, so it is refused."""

    format = BookFormat.EPD

    def __init__(self) -> None:
        self.positions = 0

    def line(self, number: int, text: str) -> None:
        if not text:
            return
        if problem := _fen_problem(text):
            raise BookError(f"Line {number}: {problem}.")
        self.positions += 1

    def end(self) -> None:
        pass


class _Pgn:
    """Games of tag pairs and movetext, each ending with its result. Every game is
    one opening. The moves are checked for form, not for legality."""

    format = BookFormat.PGN

    def __init__(self) -> None:
        self.positions = 0
        self._in_game = False
        self._in_comment = False
        self._depth = 0

    def line(self, number: int, text: str) -> None:
        stripped = text.strip()
        if not self._in_comment:
            if not stripped or stripped.startswith("%"):
                return
            if stripped.startswith("[") and not self._in_game:
                self._tag(number, stripped)
                return
        self._movetext(number, stripped)

    def _tag(self, number: int, text: str) -> None:
        if not _TAG.match(text):
            raise BookError(f"Line {number}: {text[:80]!r} is not a PGN tag pair.")
        if (fen := _FEN_TAG.match(text)) and (problem := _fen_problem(fen.group(1))):
            raise BookError(f"Line {number}: the FEN tag's {problem}.")

    def _movetext(self, number: int, text: str) -> None:
        for word in _WORD.findall(text):
            if self._in_comment:
                self._in_comment = word != "}"
            elif word == "{":
                self._in_comment = True
            elif word == ";":
                return
            elif word == "(":
                self._depth += 1
            elif word == ")":
                if self._depth == 0:
                    raise BookError(f"Line {number}: a variation closes without opening.")
                self._depth -= 1
            elif word in _RESULT and self._depth == 0:
                self.positions += 1
                self._in_game = False
            else:
                self._move(number, word)
                self._in_game = True

    def _move(self, number: int, word: str) -> None:
        move = _MOVE_NUMBER.sub("", word)
        if move and not _SAN.match(move) and not _NAG.match(move):
            raise BookError(f"Line {number}: {word[:40]!r} is not a move.")

    def end(self) -> None:
        if self._in_game or self._in_comment or self._depth:
            raise BookError("The last game has no result, such as 1-0 or *.")


def _looks_like_pgn(line: str) -> bool:
    """Whether a Book's first line opens PGN: a tag pair, a comment, an escaped line or
    a move number. Anything else is read as EPD."""
    stripped = line.lstrip()
    return stripped.startswith(("[", "{", ";", "%")) or bool(_MOVE_NUMBER.match(stripped))


# --- Decompressing -----------------------------------------------------------------


@contextlib.contextmanager
def _plain(raw: Path) -> Generator[_Readable]:
    """The decompressed content of `raw`, by its first bytes."""
    with raw.open("rb") as file:
        magic = file.read(4)
    if magic.startswith(_GZIP):
        with gzip.open(raw, "rb") as plain:
            yield plain
    elif magic == _ZSTD or _is_skippable_frame(magic):
        with zstd.open(raw, "rb", options=_ZSTD_OPTIONS) as plain:
            yield plain
    elif magic == _ZIP:
        with _ArchiveFile(raw) as file, zipfile.ZipFile(file) as archive:
            file.opened()
            with archive.open(_book_member(archive)) as plain:
                yield plain
    else:
        with raw.open("rb") as plain:
            yield plain


def _is_skippable_frame(magic: bytes) -> bool:
    """Whether `magic` opens a Zstandard skippable frame, as pzstd starts its files:
    any of the sixteen magic numbers from `_ZSTD_SKIPPABLE` up."""
    return int.from_bytes(magic, "little") >> 4 == _ZSTD_SKIPPABLE >> 4


class _ArchiveFile(io.FileIO):
    """A ZIP archive's file, which refuses any read larger than `_MAX_ZIP_READ` while
    it is opening. zipfile reads the central directory in one read of the size the archive
    claims, and makes an object of each entry in it, before the Book's one file can be
    told apart; the bound keeps that to about twenty thousand entries, which
    `_book_member` then refuses."""

    def __init__(self, path: Path) -> None:
        super().__init__(path, "rb")
        self._opening = True

    def opened(self) -> None:
        """zipfile has read the central directory: reads are no longer bounded."""
        self._opening = False

    def read(self, size: int | None = -1, /) -> bytes:
        if self._opening and (size is None or not 0 <= size <= _MAX_ZIP_READ):
            raise BookError("A ZIP Book lists too many entries.")
        return super().read(size)


def _book_member(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    """The archive's one file, which holds the Book, once the archive and the file are
    checked as a ZIP Book may be."""
    if len(archive.infolist()) > _MAX_ZIP_ENTRIES:
        raise BookError("A ZIP Book lists too many entries.")
    members = [
        info
        for info in archive.infolist()
        if not info.is_dir() and not info.filename.startswith("__MACOSX/")
    ]
    if len(members) != 1:
        raise BookError(f"A ZIP Book holds one file; this one holds {len(members)}.")
    member = members[0]
    if member.flag_bits & _ZIP_ENCRYPTED:
        raise BookError("A ZIP Book may not be encrypted.")
    if member.compress_type not in _ZIP_METHODS:
        raise BookError(
            "A ZIP Book is stored or compressed with Deflate, as most tools make them;"
            " compress it again, or upload it as gzip or Zstandard."
        )
    return member


# --- Intake ------------------------------------------------------------------------


def take_in(raw: Path, staging: Path, cap: int) -> Intake:
    """Check, count and hash the Book in `raw`, and stage its plain text in `staging`,
    a directory that exists.

    Raises BookError for a file that is not a Book with at least one position, and
    BookTooLarge once the plain text passes `cap` bytes. Nothing is left staged then.
    Blocking: call it outside the event loop.
    """
    # Kept on success, as the staged Book.
    with tempfile.NamedTemporaryFile(dir=staging, prefix="book-", delete=False) as out:
        path = Path(out.name)
        try:
            with _plain(raw) as plain:
                return _copy_and_check(plain, out, cap, path)
        except (OSError, EOFError, zipfile.BadZipFile, zstd.ZstdError) as error:
            path.unlink(missing_ok=True)
            raise BookError(f"The file could not be decompressed: {error}") from error
        except BaseException:
            path.unlink(missing_ok=True)
            raise


def _without_bom(plain: _Readable) -> bytes:
    """The first chunk of `plain`, without the byte order mark it may start with:
    fastchess would read the mark as part of the first position."""
    first = b""
    while len(first) < len(_BOM) and (more := plain.read(_CHUNK)):
        first += more
    return first.removeprefix(_BOM)


def _copy_and_check(plain: _Readable, out: IO[bytes], cap: int, path: Path) -> Intake:
    digest = hashlib.sha256()
    capped = CappedWriter(out, cap, f"The Book is larger than {cap // MB} MB uncompressed.")
    lines = _Lines()
    chunk = _without_bom(plain)
    while chunk:
        try:
            capped.write(chunk)
        except FileTooLarge as error:
            raise BookTooLarge(str(error)) from error
        digest.update(chunk)
        lines.feed(chunk)
        chunk = plain.read(_CHUNK)
    reader = lines.finish()
    return Intake(path, digest.hexdigest(), reader.format, reader.positions, capped.size)


class _Lines:
    """Splits a Book into lines as fastchess does, at LF, CRLF or a lone CR, and gives
    them to the reader its first line that is not blank calls for."""

    def __init__(self) -> None:
        self._reader: _Reader | None = None
        self._number = 0
        self._pending = b""
        # The first blank line that is not empty, before the reader is chosen: given
        # to it once it is, as EPD refuses it. Readers skip every other blank line.
        self._first_spaces: tuple[int, str] | None = None

    def feed(self, chunk: bytes) -> None:
        data = self._pending + chunk
        start = 0
        for end in _LINE_END.finditer(data):
            if end.end() == len(data) and end[0] == b"\r":
                break  # It may be the first half of a CRLF.
            self._line(data[start : end.start()])
            start = end.end()
        self._pending = data[start:]
        # Less the CR that may yet be half of a CRLF.
        if len(self._pending.removesuffix(b"\r")) > _MAX_LINE:
            raise _too_long(self._number + 1)

    def finish(self) -> _Reader:
        """The reader, once every line has been read. Raises BookError for a Book with
        no positions."""
        if self._pending:
            *lines, last = _LINE_END.split(self._pending)
            for line in [*lines, last] if last else lines:
                self._line(line)
        if self._reader is not None:
            self._reader.end()
        if self._reader is None or self._reader.positions == 0:
            raise BookError("The Book has no positions.")
        return self._reader

    def _line(self, raw_line: bytes) -> None:
        self._number += 1
        if len(raw_line) > _MAX_LINE:
            raise _too_long(self._number)
        if control := _CONTROL.search(raw_line):
            raise BookError(f"Line {self._number} has a control byte, \\x{control[0][0]:02x}.")
        # Latin-1 decodes any bytes; what is checked is ASCII either way.
        text = raw_line.decode("latin-1")
        if self._reader is None:
            if not text.strip():
                if text and self._first_spaces is None:
                    self._first_spaces = (self._number, text)
                return
            self._reader = _Pgn() if _looks_like_pgn(text) else _Epd()
            if self._first_spaces is not None:
                self._reader.line(*self._first_spaces)
        self._reader.line(self._number, text)


def _too_long(number: int) -> BookError:
    return BookError(f"Line {number} is longer than {_MAX_LINE // MB} MB.")


# --- Storage -----------------------------------------------------------------------


class BookStore(FileStore):
    """The Books' plain text, under `/data/books`. A type of its own, so a Network's store
    is never passed for it: both name files by SHA-256, so a mix-up would not fail loudly."""

    async def is_live(self, db: AsyncSession, sha256: str) -> bool:
        """Whether a Book that isn't deleted has the file `sha256`."""
        live = exists().where(Book.sha256 == sha256, Book.deleted_at.is_(None))
        return bool(await db.scalar(select(live)))

    async def disk_usage(self, db: AsyncSession) -> DiskUsage:
        """The bytes of the live Books' files here, their plain text, and the files no
        live Book has."""
        return await self.usage(
            await db.scalars(select(Book.sha256).where(Book.deleted_at.is_(None)))
        )


def stage_book(store: BookStore, raw: Path, cap: int) -> AbstractAsyncContextManager[Intake]:
    """Check the Book in `raw` and stage its plain text in `store` for the block, as
    `take_in` does. The staged copy is gone afterwards, whether it was published or not."""
    return store.staged(lambda staging: take_in(raw, staging, cap))


def book_state(store: BookStore, book: Book) -> BookState:
    """Whether tests may choose the Book, or why not."""
    if book.deleted_at is not None:
        return BookState.DELETED
    return BookState.LIVE if store.has(book.sha256) else BookState.MISSING
