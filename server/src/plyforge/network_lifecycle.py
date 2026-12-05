"""A Network's life after it is added: restoration, which brings the same row back when
its file is uploaded again.

Files are per hash and rows per Engine, so a Network's file may also back other Engines'
Networks.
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
