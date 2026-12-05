"""A Book's life after it is added: deletion, which removes its file and keeps its row,
and restoration, which brings the same row back when its plain text is added again.

Deleting holds the store's `adding` lock, as adding does, so a file is never published and
removed at once.
"""

import enum
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import select

from plyforge import models
from plyforge.audit import of_book
from plyforge.books import book_state
from plyforge.defaults import TYPE_LABELS
from plyforge.permissions import may_delete_book

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection

    from pydantic import JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.audit import Auditor
    from plyforge.books import Intake
    from plyforge.file_store import FileStore


logger = logging.getLogger(__name__)

# The states of a test that may still take Batches, and so still needs its Book's file.
LIVE_STATES = frozenset(
    {models.TestState.PENDING, models.TestState.RUNNING, models.TestState.PAUSED}
)


@dataclass(frozen=True)
class TestUse:
    """A live test that opens from the Book."""

    id: int
    title: str
    state: models.TestState


class DefaultKind(enum.StrEnum):
    """The layer of defaults that names a Book."""

    INSTANCE = "instance"
    ENGINE = "engine"
    PRESET = "preset"


@dataclass(frozen=True)
class DefaultUse:
    """Defaults that name the Book: the instance's or an Engine's for a test type, or
    an Engine's Preset."""

    kind: DefaultKind
    type: models.TestType | None = None
    # The Engine, by slug, for an Engine's defaults or Preset.
    engine: str | None = None
    preset: str | None = None

    @property
    def label(self) -> str:
        """`the instance's SPRT defaults`, `stub's Fixed-games defaults` or `stub's
        Preset Fast`."""
        owner = "the instance's" if self.engine is None else f"{self.engine}'s"
        what = (
            f"Preset {self.preset}" if self.type is None else f"{TYPE_LABELS[self.type]} defaults"
        )
        return f"{owner} {what}"


@dataclass
class Usage:
    """What stops a Book from being deleted: the live tests that open from it and the
    defaults that name it."""

    tests: list[TestUse] = field(default_factory=list)
    defaults: list[DefaultUse] = field(default_factory=list)

    @property
    def blocks(self) -> bool:
        return bool(self.tests or self.defaults)

    def explain(self, name: str) -> str:
        """Why a Book called `name` may not be deleted yet, as a sentence or two."""
        clauses: list[str] = []
        advice: list[str] = []
        if self.tests:
            ids = [str(test.id) for test in self.tests]
            one = len(ids) == 1
            clauses.append(f"is used by {'test' if one else 'tests'} {_listed(ids)}")
            advice.append("stop it" if one else "stop them")
        if self.defaults:
            clauses.append(f"is the Book in {_listed([use.label for use in self.defaults])}")
            advice.append("choose another Book there")
        todo = " and ".join(advice)
        return f"{name} {' and '.join(clauses)}. {todo[0].upper()}{todo[1:]} first."


def _listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


async def usages(db: AsyncSession, hashes: Collection[str]) -> dict[str, Usage]:
    """What uses each of the Books with these hashes, by hash; every hash is there."""
    found: dict[str, Usage] = defaultdict(Usage)
    if hashes:
        for sha, test in await _live_tests(db, hashes):
            found[sha].tests.append(test)
        for sha, use in await _defaults(db, hashes):
            found[sha].defaults.append(use)
    return {sha: found[sha] for sha in hashes}


async def _live_tests(db: AsyncSession, hashes: Collection[str]) -> list[tuple[str, TestUse]]:
    sha256 = models.Test.book["sha256"].astext
    rows = await db.execute(
        select(sha256, models.Test.id, models.Test.title, models.Test.state)
        .where(sha256.in_(hashes), models.Test.state.in_(LIVE_STATES))
        .order_by(models.Test.id)
    )
    return [(sha, TestUse(test_id, title, state)) for sha, test_id, title, state in rows]


async def _defaults(db: AsyncSession, hashes: Collection[str]) -> list[tuple[str, DefaultUse]]:
    """The defaults naming each Book: the instance's, then each Engine's by slug, then
    each Preset by Engine and name."""
    instance = models.InstanceDefaults
    engine = models.EngineDefaults
    preset = models.Preset
    instance_book = instance.settings["book"].astext
    engine_book = engine.settings["book"].astext
    preset_book = preset.settings["book"].astext
    instances = await db.execute(
        select(instance_book, instance.type)
        .where(instance_book.in_(hashes))
        .order_by(instance.type)
    )
    engines = await db.execute(
        select(engine_book, models.Engine.slug, engine.type)
        .join(models.Engine, models.Engine.id == engine.engine_id)
        .where(engine_book.in_(hashes))
        .order_by(models.Engine.slug, engine.type)
    )
    presets = await db.execute(
        select(preset_book, models.Engine.slug, preset.name)
        .join(models.Engine, models.Engine.id == preset.engine_id)
        .where(preset_book.in_(hashes))
        .order_by(models.Engine.slug, preset.name)
    )
    return [
        *((sha, DefaultUse(DefaultKind.INSTANCE, type=kind)) for sha, kind in instances),
        *(
            (sha, DefaultUse(DefaultKind.ENGINE, type=kind, engine=slug))
            for sha, slug, kind in engines
        ),
        *(
            (sha, DefaultUse(DefaultKind.PRESET, engine=slug, preset=name))
            for sha, slug, name in presets
        ),
    ]


class BookInUse(Exception):
    """A live test, or a default, uses the Book."""

    def __init__(self, book: models.Book, usage: Usage) -> None:
        super().__init__(usage.explain(book.name))


class BookNotFound(Exception):
    """No Book has this hash."""


class BookForbidden(Exception):
    """Only the member who added a Book, or an approver, may delete it."""


async def delete(db: AsyncSession, store: FileStore, auditor: Auditor, sha256: str) -> models.Book:
    """Delete the Book with this hash and commit: its file goes, and its row records who
    deleted it and when. A Book already deleted stays as it was, though a file it left
    behind is removed.

    Raises BookNotFound, BookForbidden for someone who may not delete it, or BookInUse
    while a live test or a default uses it."""
    async with store.adding:
        book = await db.scalar(
            select(models.Book)
            .where(models.Book.sha256 == sha256)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if book is None:
            raise BookNotFound(sha256)
        if not may_delete_book(auditor.actor, book):
            raise BookForbidden(sha256)
        if book.deleted_at is not None:
            # Its file may have outlived an earlier deletion; this is a second chance.
            _remove_file(store, sha256)
            return book
        # Under the row's lock, which a test or default taking the Book holds until it
        # commits, so what this finds still holds when the deletion commits.
        if (usage := (await usages(db, [sha256]))[sha256]).blocks:
            raise BookInUse(book, usage)
        before = book_state(store, book)
        book.deleted_at = auditor.clock.now()
        book.deleted_by = auditor.actor
        auditor.record(
            models.AuditAction.BOOK_DELETED,
            of_book(book),
            details=_state_change(before, models.BookState.DELETED),
        )
        await db.commit()
        # Only once the deletion is kept: a commit that fails leaves the Book whole.
        _remove_file(store, sha256)
        return book


def _remove_file(store: FileStore, sha256: str) -> None:
    """Remove a deleted Book's file. Should that fail, the Book stays deleted: workers
    are never sent a deleted Book's file, and deleting it again tries once more."""
    try:
        store.remove(sha256)
    except OSError:
        logger.exception("Could not remove the file of deleted Book %s", sha256)


async def restore(  # noqa: PLR0913  # the Book, its plain text and what records it
    db: AsyncSession,
    store: FileStore,
    auditor: Auditor,
    book: models.Book,
    intake: Intake,
    *,
    source: str | None,
    committed: Callable[[], Awaitable[bool]],
) -> None:
    """Bring back a Book that someone deleted, or whose file went missing, from a staged
    copy of its plain text, and commit: the same row, as it was, so history stays whole.
    `committed` says whether the Book is live after a commit that raised, as for
    `FileStore.publishing`. Hold `store.adding`."""
    before = book_state(store, book)
    book.deleted_at = None
    book.deleted_by = None
    auditor.record(
        models.AuditAction.BOOK_RESTORED,
        of_book(book),
        details={**_state_change(before, models.BookState.LIVE), "source": source},
    )
    async with store.publishing(intake, committed=committed):
        await db.commit()


def _state_change(before: models.BookState, after: models.BookState) -> dict[str, JsonValue]:
    return {"state": {"from": before.value, "to": after.value}}
