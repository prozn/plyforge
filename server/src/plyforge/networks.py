"""Network storage.

A Network is kept exactly as it was uploaded: no decompression and no parsing. A
`NetworkStore` keeps each file under `/data/networks`, named by the full SHA-256 of its
bytes. Rows are per Engine and files per hash, so one file may back Networks of several
Engines.
"""

import hashlib
import os
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import exists, select

from plyforge.file_store import FileStore
from plyforge.models import Network, NetworkState

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncSession

    from plyforge.file_store import DiskUsage

_CHUNK = 1 << 20


class NetworkStore(FileStore):
    """The Networks' files, under `/data/networks`. A type of its own, so the Books' store
    is never passed for it: both name files by SHA-256, so a mix-up would not fail loudly."""

    async def is_live(self, db: AsyncSession, sha256: str) -> bool:
        """Whether a Network of any Engine that isn't deleted has the file `sha256`."""
        live = exists().where(Network.sha256 == sha256, Network.deleted_at.is_(None))
        return bool(await db.scalar(select(live)))

    async def disk_usage(self, db: AsyncSession) -> DiskUsage:
        """The bytes of the files live Networks have here, each file once however many
        Engines' Networks share it, and the files no live Network has."""
        rows = await db.execute(
            select(Network.sha256, Network.size).where(Network.deleted_at.is_(None))
        )
        return await self.usage([(sha256, size) for sha256, size in rows])


@dataclass(frozen=True)
class StagedNetwork:
    """A Network's file, staged at `path` until it is published or discarded."""

    path: Path
    sha256: str
    size: int


def take_in(raw: Path, staging: Path) -> StagedNetwork:
    """Hash the Network in `raw` and stage it in `staging`, the directory `raw` is in, as
    it is. Blocking: call it outside the event loop."""
    digest = hashlib.sha256()
    size = 0
    with raw.open("rb") as file:
        while chunk := file.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    # A second name for the same bytes, which outlives the scratch file's, rather than a
    # copy of a file that may be hundreds of megabytes.
    path = staging / f"network-{secrets.token_hex(8)}"
    os.link(raw, path)
    return StagedNetwork(path, digest.hexdigest(), size)


def stage_network(store: NetworkStore, raw: Path) -> AbstractAsyncContextManager[StagedNetwork]:
    """Stage the Network in `raw`, a scratch file of `store`, for the block. The staged
    copy is gone afterwards, whether it was published or not."""
    return store.staged(lambda staging: take_in(raw, staging))


def network_state(store: NetworkStore, network: Network) -> NetworkState:
    """Whether tests may choose the Network, or why not."""
    if network.deleted_at is not None:
        return NetworkState.DELETED
    return NetworkState.LIVE if store.has(network.sha256) else NetworkState.MISSING
