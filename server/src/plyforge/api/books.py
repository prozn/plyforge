"""Books: instance-wide openings that any member may add by upload.

A Book whose plain text the instance already has comes back as the existing Book,
however it was compressed or named; if it was deleted, or its file went missing, that
restores it. A Book may be deleted while no live test or default uses it.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Query, Request, Response
from psycopg.errors import UniqueViolation
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from plyforge import book_lifecycle, models
from plyforge.api.deps import CurrentAuditor, CurrentUser, Db, ServicesDep
from plyforge.api.schemas import Book, BookDefault, BookPage, BookTest, BookUpload, PagingQuery
from plyforge.audit import of_book
from plyforge.books import BookError, BookTooLarge, Intake, book_state, stage_book
from plyforge.defaults import BookRef, book_issues, books_named
from plyforge.file_store import MB, FileTooLarge, arrival_writer
from plyforge.problems import RESPONSES, Problem

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.audit import Auditor
    from plyforge.book_lifecycle import Usage
    from plyforge.defaults import RawLayer
    from plyforge.file_store import FileStore
    from plyforge.problems import ValidationIssue
    from plyforge.services import Services

router = APIRouter(prefix="/api/v1/books", tags=["books"], responses=RESPONSES)


async def _views(db: AsyncSession, store: FileStore, books: Sequence[models.Book]) -> list[Book]:
    found = await book_lifecycle.usages(db, [book.sha256 for book in books])
    return [_view(book, store, found[book.sha256]) for book in books]


async def _book(db: AsyncSession, store: FileStore, book: models.Book) -> Book:
    [view] = await _views(db, store, [book])
    return view


def _view(book: models.Book, store: FileStore, usage: Usage) -> Book:
    return Book(
        sha256=book.sha256,
        state=book_state(store, book),
        name=book.name,
        variant=book.variant,
        format=book.format,
        positions=book.positions,
        size=book.size,
        plies=book.plies,
        filename=book.filename,
        added_by=book.added_by.username,
        added_at=book.added_at,
        deleted_by=None if book.deleted_by is None else book.deleted_by.username,
        deleted_at=book.deleted_at,
        in_use_by=[BookTest(id=t.id, title=t.title, state=t.state) for t in usage.tests],
        defaults=[
            BookDefault(kind=d.kind, type=d.type, engine=d.engine, preset=d.preset)
            for d in usage.defaults
        ],
    )


async def _by_sha256(db: AsyncSession, sha256: str) -> models.Book | None:
    return await db.scalar(select(models.Book).where(models.Book.sha256 == sha256))


async def books_by_sha256(
    db: AsyncSession, hashes: Collection[str], *, for_share: bool = False
) -> dict[str, models.Book]:
    """The Books with these hashes, by hash; a hash no Book has is left out.

    `for_share` is for a change that will name them, such as a new test or a default: it
    reads them afresh and holds them until that change commits, so a Book is never
    deleted between being checked here and being named.
    """
    if not hashes:
        return {}
    query = select(models.Book).where(models.Book.sha256.in_(sorted(hashes)))
    if for_share:
        query = (
            query.order_by(models.Book.sha256)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    books = await db.scalars(query)
    return {book.sha256: book for book in books}


async def book_refs(
    db: AsyncSession, store: FileStore, hashes: Collection[str], *, for_share: bool = False
) -> dict[str, BookRef]:
    """The Books with these hashes as the defaults resolver needs them; `for_share` as for
    `books_by_sha256`."""
    found = await books_by_sha256(db, hashes, for_share=for_share)
    return {sha: BookRef(book.name, book_state(store, book)) for sha, book in found.items()}


async def layer_book_issues(
    db: AsyncSession, store: FileStore, layer: RawLayer, at: tuple[str | int, ...]
) -> list[ValidationIssue]:
    """What is wrong with the Book a layer about to be saved names, located at `at` and
    `book`: a layer may name only a live Book, or none. The Book is held until the
    layer commits."""
    books = await book_refs(db, store, books_named(layer), for_share=True)
    return book_issues(layer.get("book"), books, (*at, "book"))


async def _cap(db: Db) -> int:
    settings = await db.get_one(models.InstanceSettings, 1)
    return settings.max_book_mb * MB


@router.get("")
async def list_books(
    _: CurrentUser, db: Db, services: ServicesDep, paging: PagingQuery
) -> BookPage:
    """Every Book on the instance, by name."""
    total = await db.scalar(select(func.count()).select_from(models.Book))
    books = await db.scalars(
        select(models.Book)
        .order_by(func.lower(models.Book.name))
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return BookPage(
        items=await _views(db, services.books, books.all()),
        total=total or 0,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.get("/{sha256}")
async def get_book(sha256: str, _: CurrentUser, db: Db, services: ServicesDep) -> Book:
    """The Book whose plain text has this SHA-256."""
    if (book := await _by_sha256(db, sha256)) is None:
        raise _not_found()
    return await _book(db, services.books, book)


@router.delete("/{sha256}")
async def delete_book(sha256: str, db: Db, services: ServicesDep, auditor: CurrentAuditor) -> Book:
    """Delete a Book: its file goes and its row stays, so old tests still show what they
    used. Adding the same plain text again restores it."""
    try:
        book = await book_lifecycle.delete(db, services.books, auditor, sha256)
    except book_lifecycle.BookNotFound as error:
        raise _not_found() from error
    except book_lifecycle.BookForbidden as error:
        raise Problem(
            HTTPStatus.FORBIDDEN,
            "book-forbidden",
            "Only the member who added a Book, or an approver, may delete it.",
        ) from error
    except book_lifecycle.BookInUse as error:
        raise Problem(HTTPStatus.CONFLICT, "book-in-use", str(error)) from error
    return await _book(db, services.books, book)


def _not_found() -> Problem:
    return Problem(HTTPStatus.NOT_FOUND, "book-not-found", "There is no such Book.")


@router.post(
    "",
    status_code=HTTPStatus.CREATED,
    responses={HTTPStatus.OK: {"model": Book, "description": "The Book was already here."}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        }
    },
)
async def upload_book(  # noqa: PLR0913  # the request and its dependencies
    *,
    request: Request,
    upload: Annotated[BookUpload, Query()],
    response: Response,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
) -> Book:
    """Add a Book from an `.epd` or `.pgn` file sent as the request body, plain or
    compressed with gzip, ZIP or Zstandard. The instance checks it, counts its positions
    and keeps its plain text. A Book whose plain text is already here comes back as it
    is, with 200."""
    # The caller is signed in and may add Books before a byte of the body is read.
    cap = await _cap(db)
    # Release the connection while the body arrives and is checked, which may take
    # minutes; the Book is looked up and added on a fresh one afterwards.
    await db.commit()
    with services.books.scratch() as (raw, out):
        try:
            capped = arrival_writer(out, cap)
            if (declared := request.headers.get("content-length", "")).isdigit():
                capped.expect(int(declared))
            async for chunk in request.stream():
                capped.write(chunk)
        except FileTooLarge as error:
            raise _too_large(error) from error
        out.flush()
        return await _add(
            raw, upload, response=response, db=db, services=services, auditor=auditor, cap=cap
        )


async def _add(  # noqa: PLR0913  # the request's dependencies
    raw: Path,
    new: BookUpload,
    *,
    response: Response,
    db: Db,
    services: Services,
    auditor: Auditor,
    cap: int,
) -> Book:
    try:
        # One Book is added at a time, so the check below holds until the commit, and a
        # file published for a commit that fails can be removed without removing one
        # that a Book added at the same time relies on. Plyforge runs as one process.
        async with stage_book(services.books, raw, cap) as intake, services.books.adding:
            if (existing := await _by_sha256(db, intake.sha256)) is not None:
                if book_state(services.books, existing) is not models.BookState.LIVE:
                    # Deleted, or its file went missing: the same plain text restores it.
                    await book_lifecycle.restore(
                        db,
                        services.books,
                        auditor,
                        existing,
                        intake,
                        source=new.filename,
                        committed=lambda: _committed(services, intake.sha256),
                    )
                return await _already_here(db, existing, response, services.books)
            book = _new_book(intake, new, auditor, services)
            await _insert(db, book)
            auditor.record(
                models.AuditAction.BOOK_CREATED,
                of_book(book),
                details={
                    "variant": book.variant.value,
                    "format": book.format.value,
                    "positions": book.positions,
                    "size": book.size,
                    "source": book.filename,
                },
            )
            async with services.books.publishing(
                intake, committed=lambda: _committed(services, intake.sha256)
            ):
                await db.commit()
            return await _book(db, services.books, book)
    except BookTooLarge as error:
        raise _too_large(error) from error
    except BookError as error:
        raise Problem(HTTPStatus.UNPROCESSABLE_CONTENT, "invalid-book", str(error)) from error


async def _committed(services: Services, sha256: str) -> bool:
    """Whether the Book is in the database, and not deleted, after a commit that raised,
    as when Postgres committed but the reply was lost. True when that can't be told,
    since a file left over does less harm than a Book without its file."""
    try:
        async with services.database.session() as session:
            book = await _by_sha256(session, sha256)
            return book is not None and book.deleted_at is None
    except SQLAlchemyError, OSError:
        return True


def _new_book(intake: Intake, new: BookUpload, auditor: Auditor, services: Services) -> models.Book:
    if new.plies is not None and intake.format is not models.BookFormat.PGN:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT,
            "plies-not-pgn",
            "Only PGN Books play a set number of plies; an EPD Book plays each position.",
        )
    return models.Book(
        sha256=intake.sha256,
        name=new.name,
        variant=new.variant,
        format=intake.format,
        positions=intake.positions,
        size=intake.size,
        plies=new.plies,
        filename=new.filename,
        added_by=auditor.actor,
        added_at=services.clock.now(),
    )


async def _insert(db: Db, book: models.Book) -> None:
    db.add(book)
    try:
        await db.flush()
    except IntegrityError as error:
        if _violates(error, models.BOOK_NAME_UNIQUE):
            raise _name_taken(book.name) from error
        raise


async def _already_here(
    db: AsyncSession, book: models.Book, response: Response, store: FileStore
) -> Book:
    """The Book whose plain text was already here, answered with 200."""
    response.status_code = HTTPStatus.OK
    return await _book(db, store, book)


def _violates(error: IntegrityError, constraint: str) -> bool:
    return isinstance(error.orig, UniqueViolation) and error.orig.diag.constraint_name == constraint


def _name_taken(name: str) -> Problem:
    return Problem(
        HTTPStatus.CONFLICT, "book-name-taken", f"There is already a Book called {name}."
    )


def _too_large(error: FileTooLarge) -> Problem:
    return Problem(HTTPStatus.CONTENT_TOO_LARGE, "book-too-large", str(error))
