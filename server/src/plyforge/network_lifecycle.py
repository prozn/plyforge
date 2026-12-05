"""A Network's life after it is added: restoration, which brings the same row back when
its file is uploaded again.

Files are per hash and rows per Engine, so a Network's file may also back other Engines'
Networks: a file is removed only when no live Network needs it.
"""

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from plyforge import models
from plyforge.audit import of_network
from plyforge.networks import network_state

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.audit import Auditor
    from plyforge.db import Database
    from plyforge.networks import NetworkStore, StagedNetwork


async def needed(database: Database, sha256: str) -> bool:
    """Whether a live Network of any Engine has this file after a commit that raised, as
    when Postgres committed but the reply was lost, or the file already backed another
    Engine's Network. True when that can't be told, since a file left over does less harm
    than a Network without its file."""
    try:
        async with database.session() as session:
            found = await session.scalar(
                select(models.Network.id)
                .where(models.Network.sha256 == sha256, models.Network.deleted_at.is_(None))
                .limit(1)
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
    committed: Callable[[], Awaitable[bool]],
) -> None:
    """Bring back a Network that someone deleted, or whose file went missing, from a
    staged copy of its file, and commit: the same row, as it was, so history stays whole.
    `committed` says whether the file is still needed after a commit that raised, as for
    `FileStore.publishing`. Hold `store.adding`."""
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
    async with store.publishing(staged, committed=committed):
        await db.commit()
