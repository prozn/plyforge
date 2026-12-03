"""Books: instance-wide openings that any member may add, by upload or from a URL.

Both ways in go through the same intake, and a Book whose plain text the instance
already has comes back as the existing Book, however it was compressed or named.
"""

from dataclasses import dataclass
from http import HTTPStatus
from typing import IO, TYPE_CHECKING, Annotated

import anyio
import httpx2
from fastapi import APIRouter, Form, Response, UploadFile
from psycopg.errors import UniqueViolation
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from plyforge import models
from plyforge.api.deps import CurrentAuditor, CurrentUser, Db, ServicesDep
from plyforge.api.schemas import Book, BookImport, BookName, BookPage, BookPlies, PagingQuery
from plyforge.audit import of_book
from plyforge.books import (
    MB,
    BookError,
    BookTooLarge,
    Intake,
    arrival_writer,
    copy_capped,
)
from plyforge.problems import RESPONSES, Problem

if TYPE_CHECKING:
    from pathlib import Path

    from plyforge.audit import Auditor
    from plyforge.services import Services

router = APIRouter(prefix="/api/v1/books", tags=["books"], responses=RESPONSES)

_DOWNLOAD_TIMEOUT_SECONDS = 300
_FILENAME_LENGTH = 255


def _book(book: models.Book) -> Book:
    return Book(
        sha256=book.sha256,
        name=book.name,
        variant=book.variant,
        format=book.format,
        positions=book.positions,
        size=book.size,
        plies=book.plies,
        source_url=book.source_url,
        filename=book.filename,
        added_by=book.added_by.username,
        added_at=book.added_at,
    )


async def _by_sha256(db: Db, sha256: str) -> models.Book | None:
    return await db.scalar(select(models.Book).where(models.Book.sha256 == sha256))


async def _cap(db: Db) -> int:
    settings = await db.get_one(models.InstanceSettings, 1)
    return settings.max_book_mb * MB


@router.get("")
async def list_books(_: CurrentUser, db: Db, paging: PagingQuery) -> BookPage:
    """Every Book on the instance, by name."""
    total = await db.scalar(select(func.count()).select_from(models.Book))
    books = await db.scalars(
        select(models.Book)
        .order_by(func.lower(models.Book.name))
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return BookPage(
        items=[_book(book) for book in books],
        total=total or 0,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.get("/{sha256}")
async def get_book(sha256: str, _: CurrentUser, db: Db) -> Book:
    """The Book whose plain text has this SHA-256."""
    if (book := await _by_sha256(db, sha256)) is None:
        raise Problem(HTTPStatus.NOT_FOUND, "book-not-found", "There is no such Book.")
    return _book(book)


@router.post(
    "",
    status_code=HTTPStatus.CREATED,
    responses={HTTPStatus.OK: {"model": Book, "description": "The Book was already here."}},
)
async def upload_book(  # noqa: PLR0913  # the form's fields and the request's dependencies
    *,
    file: UploadFile,
    name: Annotated[BookName, Form()],
    variant: Annotated[models.BookVariant, Form()],
    response: Response,
    db: Db,
    services: ServicesDep,
    auditor: CurrentAuditor,
    plies: Annotated[BookPlies | None, Form()] = None,
) -> Book:
    """Add a Book from an `.epd` or `.pgn` file, plain or compressed with gzip, ZIP or
    Zstandard. The instance checks it, counts its positions and keeps its plain text.
    A Book whose plain text is already here comes back as it is, with 200."""
    cap = await _cap(db)
    with services.books.scratch() as (raw, out):
        await anyio.to_thread.run_sync(_copy_upload, file.file, out, cap)
        filename = None if file.filename is None else file.filename[:_FILENAME_LENGTH]
        new = _NewBook(name, variant, plies, source_url=None, filename=filename)
        return await _add(
            raw, new, response=response, db=db, services=services, auditor=auditor, cap=cap
        )


@router.post(
    "/import",
    status_code=HTTPStatus.CREATED,
    responses={HTTPStatus.OK: {"model": Book, "description": "The Book was already here."}},
)
async def import_book(
    body: BookImport, response: Response, db: Db, services: ServicesDep, auditor: CurrentAuditor
) -> Book:
    """Add a Book from a URL, which the instance downloads once. Otherwise as an upload."""
    cap = await _cap(db)
    with services.books.scratch() as (raw, out):
        await _download(services, body.url, out, cap)
        new = _NewBook(body.name, body.variant, body.plies, source_url=body.url, filename=None)
        return await _add(
            raw, new, response=response, db=db, services=services, auditor=auditor, cap=cap
        )


def _copy_upload(source: IO[bytes], target: IO[bytes], cap: int) -> None:
    try:
        copy_capped(source, target, cap)
    except BookTooLarge as error:
        raise _too_large(error) from error


async def _download(services: Services, url: str, target: IO[bytes], cap: int) -> None:
    try:
        httpx2.URL(url)
    except httpx2.InvalidURL as error:
        raise Problem(
            HTTPStatus.UNPROCESSABLE_CONTENT, "invalid-book-url", f"{url} is no URL: {error}"
        ) from error
    try:
        async with (
            httpx2.AsyncClient(
                transport=services.downloads,
                timeout=_DOWNLOAD_TIMEOUT_SECONDS,
                follow_redirects=True,
            ) as client,
            client.stream("GET", url) as reply,
        ):
            if not reply.is_success:
                raise _download_failed(f"{url} answered {reply.status_code}.")
            capped = arrival_writer(target, cap)
            async for chunk in reply.aiter_bytes():
                capped.write(chunk)
    except BookTooLarge as error:
        raise _too_large(error) from error
    # A redirect may lead to a URL that is no URL.
    except (httpx2.HTTPError, httpx2.InvalidURL) as error:
        raise _download_failed(f"{url} could not be downloaded: {error}") from error
    target.flush()


@dataclass(frozen=True)
class _NewBook:
    """What the member says about a Book they add, and where it came from."""

    name: str
    variant: models.BookVariant
    plies: int | None
    source_url: str | None
    filename: str | None


async def _add(  # noqa: PLR0913  # the request's dependencies
    raw: Path,
    new: _NewBook,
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
        async with services.books.staged(raw, cap) as intake, services.books.adding:
            if (existing := await _by_sha256(db, intake.sha256)) is not None:
                if not services.books.has(intake.sha256):
                    # Its file went missing: the same plain text restores it.
                    services.books.publish(intake)
                return _already_here(existing, response)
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
                    "source": book.source_url or book.filename,
                },
            )
            async with services.books.publishing(
                intake, committed=lambda: _committed(services, intake.sha256)
            ):
                await db.commit()
            return _book(book)
    except BookTooLarge as error:
        raise _too_large(error) from error
    except BookError as error:
        raise Problem(HTTPStatus.UNPROCESSABLE_CONTENT, "invalid-book", str(error)) from error


async def _committed(services: Services, sha256: str) -> bool:
    """Whether the Book is in the database after a commit that raised, as when Postgres
    committed but the reply was lost. True when that can't be told, since a file left
    over does less harm than a Book without its file."""
    try:
        async with services.database.session() as session:
            return await _by_sha256(session, sha256) is not None
    except SQLAlchemyError, OSError:
        return True


def _new_book(intake: Intake, new: _NewBook, auditor: Auditor, services: Services) -> models.Book:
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
        source_url=new.source_url,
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


def _already_here(book: models.Book, response: Response) -> Book:
    """The Book whose plain text was already here, answered with 200."""
    response.status_code = HTTPStatus.OK
    return _book(book)


def _violates(error: IntegrityError, constraint: str) -> bool:
    return isinstance(error.orig, UniqueViolation) and error.orig.diag.constraint_name == constraint


def _name_taken(name: str) -> Problem:
    return Problem(
        HTTPStatus.CONFLICT, "book-name-taken", f"There is already a Book called {name}."
    )


def _too_large(error: BookTooLarge) -> Problem:
    return Problem(HTTPStatus.CONTENT_TOO_LARGE, "book-too-large", str(error))


def _download_failed(detail: str) -> Problem:
    return Problem(HTTPStatus.BAD_GATEWAY, "book-download-failed", detail)
