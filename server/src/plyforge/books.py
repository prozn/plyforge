"""Book intake and storage.

Uploads come through `take_in`: it decompresses the file (plain,
gzip, ZIP or Zstandard, told apart by their first bytes), checks the EPD or PGN text
inside line by line, counts its playable positions and hashes it, without ever holding
it in memory. A byte order mark is left out, since fastchess would read it as part of
the first position. `BookStore` keeps each Book's plain text under `/data/books`, named by
the full SHA-256 of that text, so equal Books share one file however they arrived.
"""

import contextlib
import gzip
import hashlib
import os
import re
import tempfile
import zipfile
from compression import zstd
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TYPE_CHECKING, Protocol

import anyio
from pydantic import BaseModel, ConfigDict, JsonValue

from plyforge.models import Book, BookFormat, BookState, BookVariant

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Generator

_CHUNK = 1 << 20
_GZIP = b"\x1f\x8b"
_ZIP = b"PK\x03\x04"
_ZSTD = b"\x28\xb5\x2f\xfd"
_BOM = b"\xef\xbb\xbf"
_LINE_END = re.compile(rb"\r\n|\r|\n")
MB = 1024 * 1024
# What a compressed file may hold beyond its Book: its headers, or the little a format
# adds to text it can't shrink.
ARCHIVE_HEADROOM = MB


class BookError(Exception):
    """The file is not a Book Plyforge can play from."""


class BookTooLarge(BookError):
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
    elif magic == _ZSTD:
        with zstd.open(raw, "rb") as plain:
            yield plain
    elif magic == _ZIP:
        with zipfile.ZipFile(raw) as archive, archive.open(_only_member(archive)) as plain:
            yield plain
    else:
        with raw.open("rb") as plain:
            yield plain


def _only_member(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    members = [
        info
        for info in archive.infolist()
        if not info.is_dir() and not info.filename.startswith("__MACOSX/")
    ]
    if len(members) != 1:
        raise BookError(f"A ZIP Book holds one file; this one holds {len(members)}.")
    return members[0]


# --- Intake ------------------------------------------------------------------------


def take_in(raw: Path, staging: Path, cap: int) -> Intake:
    """Check, count and hash the Book in `raw`, and stage its plain text in `staging`.

    Raises BookError for a file that is not a Book with at least one position, and
    BookTooLarge once the plain text passes `cap` bytes. Nothing is left staged then.
    Blocking: call it outside the event loop.
    """
    staging.mkdir(parents=True, exist_ok=True)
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
        capped.write(chunk)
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
        # Blank lines before the reader is chosen, given to it once it is.
        self._blank: list[tuple[int, str]] = []

    def feed(self, chunk: bytes) -> None:
        data = self._pending + chunk
        # A CR at the end may be the first half of a CRLF.
        held = b"\r" if data.endswith(b"\r") else b""
        *lines, self._pending = _LINE_END.split(data.removesuffix(held))
        self._pending += held
        for line in lines:
            self._line(line)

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
        # Latin-1 decodes any bytes; what is checked is ASCII either way.
        text = raw_line.decode("latin-1")
        if self._reader is None:
            if not text.strip():
                self._blank.append((self._number, text))
                return
            self._reader = _Pgn() if _looks_like_pgn(text) else _Epd()
            for number, blank in self._blank:
                self._reader.line(number, blank)
        self._reader.line(self._number, text)


class CappedWriter:
    """Writes to `target`, raising BookTooLarge with `message` once more than `cap`
    bytes came."""

    def __init__(self, target: IO[bytes], cap: int, message: str) -> None:
        self.size = 0
        self._target = target
        self._cap = cap
        self._message = message

    def expect(self, size: int) -> None:
        """Refuse at once what is declared to be `size` bytes, if that passes the cap."""
        if size > self._cap:
            raise BookTooLarge(self._message)

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        self.expect(self.size)
        self._target.write(chunk)


# --- Storage -----------------------------------------------------------------------


class BookStore:
    """Each Book's plain text under `root`, named by its SHA-256."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.staging = root / ".staging"
        # Held while a Book is checked for, recorded, published and committed.
        self.adding = anyio.Lock()

    def path(self, sha256: str) -> Path:
        return self.root / sha256

    def publish(self, intake: Intake) -> None:
        """Move a staged Book into place. Equal Books have equal bytes, so replacing one
        published at the same time is harmless."""
        os.replace(intake.path, self.path(intake.sha256))

    def remove(self, sha256: str) -> None:
        self.path(sha256).unlink(missing_ok=True)

    @contextlib.asynccontextmanager
    async def staged(self, raw: Path, cap: int) -> AsyncGenerator[Intake]:
        """Check the Book in `raw` and stage its plain text for the block, as `take_in`
        does. The staged copy is gone afterwards, whether it was published or not."""
        intake = await anyio.to_thread.run_sync(take_in, raw, self.staging, cap)
        try:
            yield intake
        finally:
            intake.path.unlink(missing_ok=True)

    def has(self, sha256: str) -> bool:
        return self.path(sha256).is_file()

    def state(self, book: Book) -> BookState:
        """Whether tests may choose the Book, or why not."""
        if book.deleted_at is not None:
            return BookState.DELETED
        return BookState.LIVE if self.has(book.sha256) else BookState.MISSING

    @contextlib.asynccontextmanager
    async def publishing(
        self, intake: Intake, committed: Callable[[], Awaitable[bool]]
    ) -> AsyncGenerator[None]:
        """Publish a staged Book for the commit the block makes, so a committed Book
        always has its file. If the block fails, the file is removed again unless
        `committed` says the commit went through after all. Hold `adding`."""
        self.publish(intake)
        try:
            yield
        except BaseException:
            if not await committed():
                self.remove(intake.sha256)
            raise

    @contextlib.contextmanager
    def scratch(self) -> Generator[tuple[Path, IO[bytes]]]:
        """A scratch file in the staging directory for an upload as it arrived, removed
        afterwards."""
        self.staging.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.staging, prefix="raw-") as file:
            yield Path(file.name), file


def arrival_writer(target: IO[bytes], cap: int) -> CappedWriter:
    """A writer for a file as it arrives, compressed or not. It allows a little over
    `cap` for an archive's own headers around a Book of exactly `cap` bytes."""
    return CappedWriter(target, cap + ARCHIVE_HEADROOM, f"The file is larger than {cap // MB} MB.")
