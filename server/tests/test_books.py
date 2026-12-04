"""Adding Books: uploads, checked, counted and stored by content hash."""

import gzip
import hashlib
import io
import zipfile
from compression import zstd
from http import HTTPStatus
from typing import TYPE_CHECKING

import anyio
import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from conftest import CSRF
from plyforge.db import Database

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from conftest import Instance, StartInstance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

# Three positions, one with EPD opcodes after the four FEN fields.
EPD_POSITIONS = 3
EPD = (
    b"rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3\n"
    b"rnbqkbnr/pp1ppppp/8/2p5/4P3/8/PPPP1PPP/RNBQKBNR w KQkq c6 0 2\n"
    b'r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - c0 "Italian";\n'
)


async def set_instance_book(client: httpx2.AsyncClient, book: str | None) -> httpx2.Response:
    """Make `book`, by SHA-256, the instance's default Book for Fixed-games tests; None
    for no Book."""
    shipped = (await client.get("/api/v1/instance/defaults/fixed_games")).json()
    return await client.put("/api/v1/instance/defaults/fixed_games", json={**shipped, "book": book})


async def upload(
    browser: httpx2.AsyncClient,
    content: bytes,
    filename: str = "book.epd",
    **fields: object,
) -> httpx2.Response:
    params = {"name": "Openings", "variant": "standard", "filename": filename, **fields}
    return await browser.post(
        "/api/v1/books", params={key: str(value) for key, value in params.items()}, content=content
    )


async def test_a_member_uploads_an_epd_book_which_is_counted_and_stored(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    member = await instance.join("bea")

    response = await upload(member, EPD, name="Three moves")

    assert response.status_code == HTTPStatus.CREATED, response.text
    sha256 = hashlib.sha256(EPD).hexdigest()
    book = response.json()
    assert book == {
        "sha256": sha256,
        "state": "live",
        "name": "Three moves",
        "variant": "standard",
        "format": "epd",
        "positions": 3,
        "size": len(EPD),
        "plies": None,
        "filename": "book.epd",
        "added_by": "bea",
        "added_at": "2026-01-01T12:00:00Z",
        "deleted_by": None,
        "deleted_at": None,
        "in_use_by": [],
        "defaults": [],
    }
    assert instance.books_dir.joinpath(sha256).read_bytes() == EPD
    assert (await member.get(f"/api/v1/books/{sha256}")).json() == book
    listed = (await member.get("/api/v1/books")).json()
    assert listed == {"items": [book], "total": 1, "limit": 50, "offset": 0}


@pytest.mark.parametrize("compression", [None, "gzip"])
async def test_a_byte_order_mark_is_left_out_of_the_stored_book(
    instance: Instance, compression: str | None
) -> None:
    """fastchess reads a byte order mark as part of the first position, so the Book is
    stored, hashed and counted without it: the same Book as one that never had it."""
    await instance.create_first_admin()
    plain = b"\xef\xbb\xbf" + EPD
    content, filename = (
        (plain, "book.epd")
        if compression is None
        else (
            gzip.compress(plain),
            "book.epd.gz",
        )
    )

    response = await upload(instance.client, content, filename=filename)

    assert response.status_code == HTTPStatus.CREATED, response.text
    sha256 = hashlib.sha256(EPD).hexdigest()
    book = response.json()
    assert (book["sha256"], book["size"], book["positions"]) == (sha256, len(EPD), 3)
    assert instance.books_dir.joinpath(sha256).read_bytes() == EPD


def zipped(content: bytes, *names: str) -> bytes:
    """A ZIP archive holding `content` under each name, `book.epd` by default."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names or ("book.epd",):
            archive.writestr(name, content)
    return buffer.getvalue()


COMPRESSIONS = {
    "gzip": (gzip.compress, "book.epd.gz"),
    "zip": (zipped, "book.zip"),
    "zstd": (zstd.compress, "book.epd.zst"),
}


@pytest.mark.parametrize("compression", list(COMPRESSIONS))
@pytest.mark.parametrize("kind", ["epd", "pgn"])
async def test_a_compressed_book_is_stored_as_its_plain_text(
    instance: Instance, compression: str, kind: str
) -> None:
    await instance.create_first_admin()
    compress, filename = COMPRESSIONS[compression]
    content, positions = (EPD, EPD_POSITIONS) if kind == "epd" else (PGN, 2)

    response = await upload(instance.client, compress(content), filename=filename)

    assert response.status_code == HTTPStatus.CREATED, response.text
    book = response.json()
    sha256 = hashlib.sha256(content).hexdigest()
    assert (book["sha256"], book["format"], book["positions"], book["size"]) == (
        sha256,
        kind,
        positions,
        len(content),
    )
    assert book["filename"] == filename
    assert instance.books_dir.joinpath(sha256).read_bytes() == content


async def test_the_same_plain_text_returns_the_existing_book_however_it_arrives(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    first = (await upload(instance.client, EPD, name="Openings")).json()

    for compress, filename in COMPRESSIONS.values():
        again = await upload(instance.client, compress(EPD), filename=filename, name="Another")
        assert again.status_code == HTTPStatus.OK, again.text
        assert again.json() == first

    listed = (await instance.client.get("/api/v1/books")).json()
    assert listed["total"] == 1


# Two games, one from a FEN, with comments, a variation and a NAG along the way.
PGN = b"""[Event "Openings"]
[Site "?"]
[Result "*"]

1. e4 e5 2. Nf3 {The main line,
spread over two lines} Nc6 (2... d6 $1) 3. Bb5 *

[Event "Openings"]
[FEN "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"]
[Result "1/2-1/2"]

1... c5 2. Nf3 d6 3. d4 cxd4 4. Nxd4 Nf6 5. Nc3 a6 1/2-1/2
"""


async def test_a_pgn_book_counts_its_games_and_keeps_its_plies(instance: Instance) -> None:
    await instance.create_first_admin()

    response = await upload(instance.client, PGN, filename="book.pgn", variant="frc", plies=8)

    assert response.status_code == HTTPStatus.CREATED, response.text
    book = response.json()
    assert (book["format"], book["positions"], book["plies"], book["variant"]) == (
        "pgn",
        2,
        8,
        "frc",
    )


async def test_plies_are_for_pgn_books_only(instance: Instance) -> None:
    await instance.create_first_admin()

    response = await upload(instance.client, EPD, plies=8)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert response.json()["type"] == "plies-not-pgn"
    assert await stored(instance) == ([], 0)


async def stored(instance: Instance) -> tuple[list[str], int]:
    """The files in the Book store, staging included, and how many Books are listed."""
    files = sorted(
        str(path.relative_to(instance.books_dir))
        for path in instance.books_dir.rglob("*")
        if path.is_file()
    )
    listed = (await instance.client.get("/api/v1/books")).json()
    return files, listed["total"]


INVALID = {
    "not chess": (b"hello world\n", "book.epd"),
    "seven ranks": (b"rnbqkbnr/pppppppp/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -\n", "book.epd"),
    "no black king": (b"rnbq1bnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w - -\n", "book.epd"),
    "bad side": (b"rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR x KQkq -\n", "book.epd"),
    "bad line later": (EPD + b"rnbqkbnr/ppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -\n", "book.epd"),
    "game without result": (b'[Event "?"]\n\n1. e4 e5 2. Nf3\n', "book.pgn"),
    "not a move": (b'[Event "?"]\n\n1. e4 hello *\n', "book.pgn"),
    "bad tag": (b"[Event Openings]\n\n1. e4 *\n", "book.pgn"),
    "bad fen tag": (b'[FEN "8/8/8/8/8/8/8/8 w - -"]\n\n1... e5 *\n', "book.pgn"),
    "corrupt gzip": (gzip.compress(EPD)[:-12], "book.epd.gz"),
    "corrupt zstd": (zstd.compress(EPD)[:-6], "book.epd.zst"),
    "zip of two files": (zipped(EPD, "a.epd", "b.epd"), "books.zip"),
    "line of spaces": (EPD + b"   \n", "book.epd"),
    "corrupt zip": (b"PK\x03\x04" + b"\x00" * 64, "book.zip"),
}


@pytest.mark.parametrize("case", list(INVALID))
async def test_an_invalid_book_is_refused_and_leaves_nothing_behind(
    instance: Instance, case: str
) -> None:
    await instance.create_first_admin()
    content, filename = INVALID[case]

    response = await upload(instance.client, content, filename=filename)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, response.text
    assert response.json()["type"] == "invalid-book"
    assert await stored(instance) == ([], 0)


@pytest.mark.parametrize(
    "content",
    [b"", b"\n\n\r\n", gzip.compress(b""), b'[Event "?"]\n[Site "?"]\n'],
    ids=["nothing", "blank lines", "empty gzip", "tags only"],
)
async def test_an_empty_book_is_refused(instance: Instance, content: bytes) -> None:
    await instance.create_first_admin()

    response = await upload(instance.client, content)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT, response.text
    assert response.json()["detail"] == "The Book has no positions."
    assert await stored(instance) == ([], 0)


MB = 1024 * 1024
# The cap on a Book's plain text a new instance starts with.
DEFAULT_CAP_MB = 512
START = b"rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -\n"


def epd_of(size: int) -> bytes:
    """A valid EPD Book of at least `size` bytes: the start position, over and over."""
    return START * (size // len(START) + 1)


async def test_books_are_capped_at_512_mb_by_default_which_admins_may_change(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    settings = await instance.client.get("/api/v1/instance/settings")
    assert settings.json()["max_book_mb"] == DEFAULT_CAP_MB

    changed = await instance.client.patch("/api/v1/instance/settings", json={"max_book_mb": 1})

    assert changed.json()["max_book_mb"] == 1
    log = (await instance.client.get("/api/v1/audit")).json()["items"]
    assert log[0]["details"] == {"max_book_mb": {"from": DEFAULT_CAP_MB, "to": 1}}


@pytest.mark.parametrize("compress", [bytes, gzip.compress, zstd.compress, zipped])
async def test_a_book_larger_than_the_cap_uncompressed_is_refused(
    instance: Instance, compress: Callable[[bytes], bytes]
) -> None:
    await instance.create_first_admin()
    await instance.client.patch("/api/v1/instance/settings", json={"max_book_mb": 1})
    content = epd_of(MB + 1)

    response = await upload(instance.client, compress(content))

    assert response.status_code == HTTPStatus.CONTENT_TOO_LARGE, response.text
    assert response.json()["type"] == "book-too-large"
    assert await stored(instance) == ([], 0)
    under_the_cap = content[: MB - MB % len(START)]
    accepted = await upload(instance.client, compress(under_the_cap))
    assert accepted.status_code == HTTPStatus.CREATED, accepted.text


async def test_a_book_name_is_unique_on_the_instance_in_any_case(instance: Instance) -> None:
    await instance.create_first_admin()
    member = await instance.join("bea")
    first = (await upload(instance.client, EPD, name="Noob 3 moves")).json()

    response = await upload(member, PGN, filename="book.pgn", name=" noob 3 MOVES ")

    assert response.status_code == HTTPStatus.CONFLICT, response.text
    assert response.json()["type"] == "book-name-taken"
    assert await stored(instance) == ([first["sha256"]], 1)


async def test_adding_a_book_is_audited(instance: Instance) -> None:
    await instance.create_first_admin()
    member = await instance.join("bea")
    book = (await upload(member, PGN, filename="book.pgn", name="Two games", plies=6)).json()
    await upload(member, gzip.compress(PGN), filename="again.pgn.gz", name="Again")

    log = (await instance.client.get("/api/v1/audit")).json()["items"]

    assert [entry["action"] for entry in log].count("book.created") == 1
    # The second upload found the Book whole, and changed nothing.
    assert "book.restored" not in [entry["action"] for entry in log]
    entry = log[0]
    subject = (entry["subject_type"], entry["subject_id"], entry["subject_label"])
    assert (entry["action"], entry["actor"]) == ("book.created", "bea")
    assert subject == ("book", book["sha256"], "Two games")
    assert entry["details"] == {
        "variant": "standard",
        "format": "pgn",
        "positions": 2,
        "size": len(PGN),
        "source": "book.pgn",
    }


async def test_the_same_book_added_at_once_makes_one_book(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        compressions = [bytes, gzip.compress, zstd.compress, zipped] * 2
        responses: list[httpx2.Response] = []

        async def add(number: int, compress: Callable[[bytes], bytes]) -> None:
            responses.append(await upload(instance.client, compress(EPD), name=f"Book {number}"))

        async with anyio.create_task_group() as tasks:
            for number, compress in enumerate(compressions):
                tasks.start_soon(add, number, compress)

        statuses = sorted(response.status_code for response in responses)
        assert statuses == [HTTPStatus.OK] * 7 + [HTTPStatus.CREATED], [r.text for r in responses]
        assert len({response.text for response in responses}) == 1
        assert await stored(instance) == ([hashlib.sha256(EPD).hexdigest()], 1)
        log = (await instance.client.get("/api/v1/audit")).json()["items"]
        assert [entry["action"] for entry in log].count("book.created") == 1


@pytest.mark.parametrize(
    "prefix",
    [b"\xef\xbb\xbf", b"{Exported by a GUI}\n", b"; a header comment\n", b"%escaped line\n"],
    ids=["byte order mark", "brace comment", "rest-of-line comment", "escape"],
)
async def test_a_pgn_book_may_open_with_a_byte_order_mark_or_a_comment(
    instance: Instance, prefix: bytes
) -> None:
    await instance.create_first_admin()

    response = await upload(instance.client, prefix + PGN, filename="book.pgn")

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert (response.json()["format"], response.json()["positions"]) == ("pgn", 2)


async def test_an_existing_book_is_returned_whatever_plies_are_given(instance: Instance) -> None:
    await instance.create_first_admin()
    first = (await upload(instance.client, EPD)).json()

    again = await upload(instance.client, EPD, plies=8)

    assert again.status_code == HTTPStatus.OK, again.text
    assert again.json() == first


async def test_a_book_whose_commit_postgres_refuses_leaves_no_file(
    start_instance: StartInstance, own_database: str
) -> None:
    async with start_instance(database=Database.connect(own_database)) as instance:
        await instance.create_first_admin()
        await refuse_commits_of_books(own_database, refuse=True)
        # A browser that sees the 500 the instance answers, as a real one would.
        browser = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=instance.app, raise_app_exceptions=False),
            base_url=instance.url,
            headers=CSRF,
            cookies=instance.client.cookies,
        )
        async with browser:
            refused = await upload(browser, EPD)

        assert refused.status_code == HTTPStatus.INTERNAL_SERVER_ERROR, refused.text
        assert await stored(instance) == ([], 0)
        await refuse_commits_of_books(own_database, refuse=False)
        retried = await upload(instance.client, EPD)
        assert retried.status_code == HTTPStatus.CREATED, retried.text
        assert await stored(instance) == ([hashlib.sha256(EPD).hexdigest()], 1)


async def refuse_commits_of_books(url: str, *, refuse: bool) -> None:
    """Make Postgres refuse, at COMMIT, any transaction that adds a Book, through a
    deferred constraint trigger, or stop refusing."""
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        if refuse:
            await connection.execute(
                text(
                    "CREATE FUNCTION refuse_book() RETURNS trigger LANGUAGE plpgsql AS"
                    " $$ BEGIN RAISE EXCEPTION 'refused at commit'; END $$"
                )
            )
            await connection.execute(
                text(
                    "CREATE CONSTRAINT TRIGGER refuse_book AFTER INSERT ON books"
                    " DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION refuse_book()"
                )
            )
        else:
            await connection.execute(text("DROP TRIGGER refuse_book ON books"))
            await connection.execute(text("DROP FUNCTION refuse_book()"))
    await engine.dispose()


@pytest.mark.parametrize("ending", [b"\n", b"\r\n", b"\r"], ids=["unix", "windows", "classic mac"])
async def test_epd_lines_may_end_as_fastchess_reads_them(instance: Instance, ending: bytes) -> None:
    await instance.create_first_admin()
    content = ending.join(EPD.splitlines()) + ending

    response = await upload(instance.client, content)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert response.json()["positions"] == EPD_POSITIONS


async def test_an_archive_of_a_book_exactly_at_the_cap_is_accepted(instance: Instance) -> None:
    await instance.create_first_admin()
    await instance.client.patch("/api/v1/instance/settings", json={"max_book_mb": 1})
    lines = START * (MB // len(START))
    exactly_the_cap = lines + b"\n" * (MB - len(lines))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("book.epd", exactly_the_cap)

    response = await upload(instance.client, buffer.getvalue(), filename="book.zip")

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert response.json()["size"] == MB


async def test_re_adding_a_book_whose_file_went_missing_restores_the_file(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    first = (await upload(instance.client, EPD)).json()
    instance.books_dir.joinpath(first["sha256"]).unlink()

    again = await upload(instance.client, gzip.compress(EPD), filename="book.epd.gz")

    assert again.status_code == HTTPStatus.OK, again.text
    assert again.json() == first
    assert instance.books_dir.joinpath(first["sha256"]).read_bytes() == EPD
    # Tests may choose it again, so the log says who mended it and from what.
    entry = (await instance.client.get("/api/v1/audit")).json()["items"][0]
    assert (entry["action"], entry["actor"], entry["subject_id"]) == (
        "book.restored",
        "ada",
        first["sha256"],
    )
    assert entry["details"] == {
        "state": {"from": "missing", "to": "live"},
        "source": "book.epd.gz",
    }


async def counted_body(sent: list[int], chunks: int = 8) -> AsyncIterator[bytes]:
    """A body of `chunks` MB of blank lines that notes each chunk the instance reads."""
    for _ in range(chunks):
        sent.append(MB)
        yield b"\n" * MB


@pytest.mark.parametrize("caller", ["signed out", "read-only token"])
async def test_an_upload_is_refused_before_its_body_is_read_unless_a_member_may_add_books(
    instance: Instance, caller: str
) -> None:
    await instance.create_first_admin()
    browser = await instance.browser()
    if caller == "read-only token":
        token = await instance.client.post(
            "/api/v1/api-tokens", json={"label": "ci", "scope": "read"}
        )
        browser.headers["Authorization"] = f"Bearer {token.json()['token']}"
    sent: list[int] = []

    # Whatever the body claims to be, the instance never reads it.
    response = await browser.post(
        "/api/v1/books",
        params={"name": "Openings", "variant": "standard"},
        headers={"Content-Type": "multipart/form-data; boundary=x"},
        content=counted_body(sent),
    )

    assert response.status_code in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}, response.text
    assert sent == []


async def test_an_upload_declared_larger_than_the_cap_is_refused_before_its_body_is_read(
    instance: Instance,
) -> None:
    await instance.create_first_admin()
    await instance.client.patch("/api/v1/instance/settings", json={"max_book_mb": 1})
    sent: list[int] = []

    response = await instance.client.post(
        "/api/v1/books",
        params={"name": "Openings", "variant": "standard"},
        headers={"Content-Length": str(8 * MB)},
        content=counted_body(sent),
    )

    assert response.status_code == HTTPStatus.CONTENT_TOO_LARGE, response.text
    assert response.json()["type"] == "book-too-large"
    assert sent == []


async def test_an_upload_holds_no_database_connection_while_its_body_arrives(
    start_instance: StartInstance, own_database: str
) -> None:
    # One connection in all: a request that waits for one fails within a second.
    engine = create_async_engine(own_database, pool_size=1, max_overflow=0, pool_timeout=1)
    async with start_instance(database=Database(engine)) as instance:
        await instance.create_first_admin()
        arrived = anyio.Event()
        finish = anyio.Event()

        async def slow_body() -> AsyncIterator[bytes]:
            yield EPD[:20]
            arrived.set()
            await finish.wait()
            yield EPD[20:]

        uploaded: list[httpx2.Response] = []

        async def add() -> None:
            uploaded.append(await upload_stream(instance.client, slow_body()))

        with anyio.fail_after(10):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(add)
                await arrived.wait()
                try:
                    listed = await instance.client.get("/api/v1/books")
                finally:
                    finish.set()

        assert listed.status_code == HTTPStatus.OK, listed.text
        assert uploaded[0].status_code == HTTPStatus.CREATED, uploaded[0].text


async def upload_stream(browser: httpx2.AsyncClient, body: AsyncIterator[bytes]) -> httpx2.Response:
    return await browser.post(
        "/api/v1/books", params={"name": "Openings", "variant": "standard"}, content=body
    )
