"""A Network's life after it is added: deletion, which keeps its row; restoration, which
brings the same row back when its file is uploaded again; and becoming its Engine's
default, or ceasing to be.

Files are per hash and rows per Engine, so a Network's file may also back other Engines'
Networks, and deleting one removes its file only when no other live Network has it.

This follows the Book rules (`book_lifecycle`) but shares no code with them beyond small
helpers: what uses a Network (tests on either side, its Engine's default, its Engine's
Presets) can't be one query with what uses a Book, nor can who may delete it or how its
file is shared, which leaves only a few lines of the sequence in common.
"""

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import SQLAlchemyError

from plyforge import models
from plyforge.audit import of_engine, of_network
from plyforge.defaults import NetworkRef, network_issues
from plyforge.networks import network_state
from plyforge.problems import listed

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection

    from pydantic import JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.audit import Auditor
    from plyforge.db import Database
    from plyforge.networks import NetworkStore, StagedNetwork
    from plyforge.problems import ValidationIssue

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TestUse:
    """A live test that plays the Network on one side or both."""

    id: int
    title: str
    state: models.TestState
    sides: tuple[models.Side, ...]


@dataclass
class Usage:
    """What stops a Network from being deleted: the live tests and Datagen runs that play
    it, being its Engine's default, and the Engine's Presets that name it."""

    tests: list[TestUse] = field(default_factory=list)
    # The live Datagen runs' IDs, in order.
    datagen_runs: list[int] = field(default_factory=list)
    default: bool = False
    # The Presets' names, in order.
    presets: list[str] = field(default_factory=list)

    @property
    def blocks(self) -> bool:
        return bool(self.tests or self.datagen_runs or self.default or self.presets)

    def explain(self, name: str, engine: str) -> str:
        """Why the Network called `name` of the Engine called `engine` may not be deleted
        yet, as a sentence or two."""
        clauses: list[str] = []
        advice: list[str] = []
        users = [
            _in_use_by("test", [test.id for test in self.tests]),
            _in_use_by("Datagen run", self.datagen_runs),
        ]
        if named := [use for use in users if use is not None]:
            clauses.append(f"is used by {listed(named)}")
            advice.append(
                "stop it" if len(self.tests) + len(self.datagen_runs) == 1 else "stop them"
            )
        if self.default:
            clauses.append(f"is {engine}'s default Network")
            advice.append("choose another default")
        if self.presets:
            noun = "Preset" if len(self.presets) == 1 else "Presets"
            clauses.append(f"is the Network in {noun} {listed(self.presets)}")
            advice.append("choose another Network there")
        todo = listed(advice)
        return f"{name} {listed(clauses)}. {todo[0].upper()}{todo[1:]} first."


def _in_use_by(noun: str, ids: list[int]) -> str | None:
    """What of one kind uses a Network, such as `tests 3 and 5`; None for nothing."""
    if not ids:
        return None
    return f"{noun if len(ids) == 1 else f'{noun}s'} {listed([str(i) for i in ids])}"


async def usages(db: AsyncSession, engine_id: int, hashes: Collection[str]) -> dict[str, Usage]:
    """What uses each of the Engine's Networks with these hashes, by hash; every hash is
    there. A Preset names only a Network of its own Engine, so only the Engine's are
    looked at."""
    found: dict[str, Usage] = defaultdict(Usage)
    if hashes:
        for sha, test in await _live_tests(db, engine_id, hashes):
            found[sha].tests.append(test)
        run = models.DatagenRun
        runs = await db.execute(
            select(run.network_sha256, run.id)
            .where(
                run.engine_id == engine_id,
                run.network_sha256.in_(hashes),
                run.state.in_(models.LIVE_STATES),
            )
            .order_by(run.id)
        )
        for sha, run_id in runs:
            if sha is not None:
                found[sha].datagen_runs.append(run_id)
        default = await db.scalar(
            select(models.Network.sha256).where(
                models.Network.engine_id == engine_id,
                models.Network.is_default,
                models.Network.sha256.in_(hashes),
            )
        )
        if default is not None:
            found[default].default = True
        preset_network = models.Preset.settings["network"].astext
        presets = await db.execute(
            select(preset_network, models.Preset.name)
            .where(models.Preset.engine_id == engine_id, preset_network.in_(hashes))
            .order_by(models.Preset.name)
        )
        for sha, preset in presets:
            found[sha].presets.append(preset)
    return {sha: found[sha] for sha in hashes}


async def _live_tests(
    db: AsyncSession, engine_id: int, hashes: Collection[str]
) -> list[tuple[str, TestUse]]:
    """The live tests playing each Network on either side, by test ID."""
    test = models.Test
    rows = await db.execute(
        select(
            test.id,
            test.title,
            test.state,
            test.dev_engine_id,
            test.dev_network_sha256,
            test.base_engine_id,
            test.base_network_sha256,
        )
        .where(
            test.state.in_(models.LIVE_STATES),
            or_(
                and_(test.dev_engine_id == engine_id, test.dev_network_sha256.in_(hashes)),
                and_(test.base_engine_id == engine_id, test.base_network_sha256.in_(hashes)),
            ),
        )
        .order_by(test.id)
    )
    uses: list[tuple[str, TestUse]] = []
    for test_id, title, state, dev_engine, dev_sha, base_engine, base_sha in rows:
        sides: dict[str, list[models.Side]] = defaultdict(list)
        for side, side_engine, sha in (
            (models.Side.DEV, dev_engine, dev_sha),
            (models.Side.BASE, base_engine, base_sha),
        ):
            if side_engine == engine_id and sha is not None and sha in hashes:
                sides[sha].append(side)
        uses += [(sha, TestUse(test_id, title, state, tuple(on))) for sha, on in sides.items()]
    return uses


async def network_of(db: AsyncSession, engine_id: int, sha256: str) -> models.Network | None:
    """The Engine's Network of this file, deleted or not, if it has one."""
    return await db.scalar(
        select(models.Network).where(
            models.Network.engine_id == engine_id, models.Network.sha256 == sha256
        )
    )


async def network_refs(
    db: AsyncSession, store: NetworkStore, engine_id: int
) -> tuple[dict[str, NetworkRef], str | None]:
    """The Engine's Networks by hash, deleted ones too, as the defaults resolver needs
    them, and its default one's hash, if it has one."""
    networks = list(
        await db.scalars(select(models.Network).where(models.Network.engine_id == engine_id))
    )
    refs = {n.sha256: NetworkRef(n.name, network_state(store, n)) for n in networks}
    default = next((n.sha256 for n in networks if n.is_default), None)
    return refs, default


async def live_network_issues(
    db: AsyncSession,
    store: NetworkStore,
    engine: models.Engine,
    sha256: str | None,
    loc: tuple[str | int, ...],
) -> list[ValidationIssue]:
    """What is wrong with naming the Network `sha256` of the Engine in a change about to
    commit, such as a new test or a Preset: it must be a live one, or None. It is read
    afresh and held until the change commits, so it is never deleted between being
    checked here and being named."""
    if sha256 is None:
        return []
    # The Engine's row first, as a change of its default locks it before its Networks
    # (`lock_engine`): holding the Network and then needing the Engine's row, as the
    # new test's foreign key does, would deadlock with one.
    await db.execute(
        select(models.Engine.id)
        .where(models.Engine.id == engine.id)
        .with_for_update(key_share=True)
    )
    network = await db.scalar(
        select(models.Network)
        .where(models.Network.engine_id == engine.id, models.Network.sha256 == sha256)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    found = (
        {} if network is None else {sha256: NetworkRef(network.name, network_state(store, network))}
    )
    return network_issues(sha256, found, engine.name, loc)


async def committed(database: Database, engine_id: int, sha256: str) -> bool:
    """Whether the Engine's Network of this file is live after a commit that raised, as
    when Postgres committed but the reply was lost. True when that can't be told, since a
    file left over does less harm than a Network without its file."""
    try:
        async with database.session() as session:
            found = await session.scalar(
                select(models.Network.id).where(
                    models.Network.engine_id == engine_id,
                    models.Network.sha256 == sha256,
                    models.Network.deleted_at.is_(None),
                )
            )
            return found is not None
    except SQLAlchemyError, OSError:
        return True


async def restore(  # noqa: PLR0913  # the Network, its file and what records it
    db: AsyncSession,
    store: NetworkStore,
    auditor: Auditor,
    network: models.Network,
    *,
    staged: StagedNetwork,
    source: str | None,
    keep_file: Callable[[], Awaitable[bool]],
) -> None:
    """Bring back a Network that someone deleted, or whose file went missing, from a
    staged copy of its file, and commit: the same row, as it was, so history stays whole.
    `keep_file` says whether the file stays after a commit that raised, as `committed`
    does for `FileStore.publishing`. Hold `store.adding`."""
    before = network_state(store, network)
    engine = await db.get_one(models.Engine, network.engine_id)
    network.deleted_at = None
    network.deleted_by = None
    auditor.record(
        models.AuditAction.NETWORK_RESTORED,
        of_network(network),
        details={
            "engine": engine.slug,
            "state": {"from": before.value, "to": models.NetworkState.LIVE.value},
            "source": source,
        },
    )
    async with store.publishing(staged, committed=keep_file):
        await db.commit()


class NetworkNotFound(Exception):
    """The Engine has no Network with this hash."""


class NetworkInUse(Exception):
    """A live test, the Engine's default or a Preset uses the Network."""

    def __init__(self, network: models.Network, engine: models.Engine, usage: Usage) -> None:
        super().__init__(usage.explain(network.name, engine.name))


class NetworkNotLive(Exception):
    """The Network is deleted or its file is missing, so tests may not choose it."""

    def __init__(self, network: models.Network) -> None:
        super().__init__(network.name)
        self.network = network


async def lock_engine(db: AsyncSession, engine: models.Engine) -> None:
    """Lock the Engine's row and reload it, so changes of its default take turns and each
    sees the Engine, and the default, as the last left them. Hold `NetworkStore.adding`
    first: adding a Network takes the store's lock and then the row's."""
    await db.execute(
        select(models.Engine)
        .where(models.Engine.id == engine.id)
        .with_for_update(of=models.Engine)
        .execution_options(populate_existing=True)
    )


async def set_default(
    db: AsyncSession,
    store: NetworkStore,
    auditor: Auditor,
    engine: models.Engine,
    sha256: str | None,
) -> models.Network | None:
    """Make the Engine's live Network with this hash its default, in place of the last, or
    leave it with none (None), and commit; returns the default. Choosing the default it
    has changes nothing. Hold `store.adding`, so no file that a failed upload is about to
    take back is taken for live, and then the Engine's lock (`lock_engine`).

    Raises NetworkNotFound, or NetworkNotLive for a deleted or missing Network."""
    previous = await db.scalar(
        select(models.Network).where(
            models.Network.engine_id == engine.id, models.Network.is_default
        )
    )
    chosen = None
    if sha256 is not None:
        chosen = await network_of(db, engine.id, sha256)
        if chosen is None:
            raise NetworkNotFound(sha256)
        if network_state(store, chosen) is not models.NetworkState.LIVE:
            raise NetworkNotLive(chosen)
    if chosen is previous:
        return chosen
    if previous is not None:
        previous.is_default = False
        # The old default must lose its flag before the new one gains it.
        await db.flush()
    if chosen is not None:
        chosen.is_default = True
    auditor.record(
        models.AuditAction.ENGINE_DEFAULT_NETWORK_SET,
        of_engine(engine),
        details={"default_network": {"from": _hash_of(previous), "to": _hash_of(chosen)}},
    )
    await db.commit()
    return chosen


def _hash_of(network: models.Network | None) -> str | None:
    return None if network is None else network.sha256


async def delete(
    db: AsyncSession, store: NetworkStore, auditor: Auditor, engine: models.Engine, sha256: str
) -> models.Network:
    """Delete the Engine's Network with this hash and commit: its row records who deleted
    it and when, and its file goes unless a live Network of another Engine has it. A
    Network already deleted stays as it was, though a file it left behind is removed.
    Hold `store.adding`, then the Engine's lock (`lock_engine`), which reloads the
    Engine, so whether it is archived is as last committed.

    Raises NetworkNotFound, or NetworkInUse while a live test or Datagen run uses it or, unless the
    Engine is archived, while it is the Engine's default or a Preset names it. An
    archived Engine starts no tests, so its default and Presets use nothing; deleting its
    default leaves it with none."""
    network = await db.scalar(
        select(models.Network)
        .where(models.Network.engine_id == engine.id, models.Network.sha256 == sha256)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if network is None:
        raise NetworkNotFound(sha256)
    if network.deleted_at is not None:
        # Its file may have outlived an earlier deletion; this is a second chance.
        await _remove_file(db, store, sha256)
        return network
    # Under the Engine's lock and the row's, which a test, a Preset or a change of the
    # default naming the Network holds until it commits, so what this finds still holds
    # when the deletion commits.
    usage = (await usages(db, engine.id, [sha256]))[sha256]
    if engine.archived_at is not None:
        usage = Usage(tests=usage.tests, datagen_runs=usage.datagen_runs)
    if usage.blocks:
        raise NetworkInUse(network, engine, usage)
    before = network_state(store, network)
    network.deleted_at = auditor.clock.now()
    network.deleted_by = auditor.actor
    details: dict[str, JsonValue] = {
        "engine": engine.slug,
        "state": {"from": before.value, "to": models.NetworkState.DELETED.value},
    }
    if network.is_default:
        network.is_default = False
        details["is_default"] = {"from": True, "to": False}
    auditor.record(models.AuditAction.NETWORK_DELETED, of_network(network), details=details)
    await db.commit()
    # Only once the deletion is kept: a commit that fails leaves the Network whole.
    await _remove_file(db, store, sha256)
    return network


async def _remove_file(db: AsyncSession, store: NetworkStore, sha256: str) -> None:
    """Remove a deleted Network's file, unless a live Network of another Engine has it.
    Should that fail, the Network stays deleted: workers are never sent a file no live
    Network has, and deleting it again tries once more."""
    try:
        if not await store.is_live(db, sha256):
            store.remove(sha256)
    except SQLAlchemyError, OSError:
        logger.exception("Could not remove the file of deleted Network %s", sha256)
