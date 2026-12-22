"""Uploading the PGNs of played Batches in the background, one at a time."""

import contextlib
import logging
from typing import TYPE_CHECKING

import anyio

from plyforge_protocol import ProblemType
from plyforge_worker.delivery import deliver
from plyforge_worker.instance import InstanceProblem
from plyforge_worker.pending import PendingPgns

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from anyio.abc import TaskGroup

    from plyforge_worker.instance import InstanceClient

logger = logging.getLogger(__name__)


class PgnUploader:
    """Keeps the PGNs the worker's Lanes hand it on disk until the instance has them,
    and uploads them oldest first. Safe for several Lanes to use at once."""

    def __init__(self, instance: InstanceClient, directory: Path, url: str) -> None:
        """PGNs wait in `directory`, apart from those for an instance not at `url`."""
        self._instance = instance
        self._pending = PendingPgns(directory, url)
        self._background: TaskGroup | None = None
        # Whether a drain is running, and whether one was asked for since it last looked.
        self._draining = False
        self._drain_again = False

    @contextlib.asynccontextmanager
    async def running(self) -> AsyncGenerator[None]:
        """Upload in the background, once woken, and finish the pending PGNs at the end.
        Cancellation leaves them on disk."""
        await self._pending.rescan()
        async with anyio.create_task_group() as background:
            self._background = background
            try:
                yield
            finally:
                self._background = None

    async def keep(self, batch_id: int, body: bytes) -> None:
        """Keep a Batch's reported games on disk until they are uploaded: in the
        background, or when not `running` by this call or the one already uploading."""
        await self._pending.add(batch_id, body)
        if self._background is None:
            await self._drain()
        else:
            self.wake()

    def wake(self) -> None:
        """Upload what is pending, if `running`: after hello or a new Batch."""
        if self._background is not None:
            self._background.start_soon(self._drain)

    async def _drain(self) -> None:
        """Upload the pending PGNs, one at a time. Only one drain runs at once: called
        during another, this has that one look again before it ends, and returns."""
        self._drain_again = True
        if self._draining:
            return
        self._draining = True
        try:
            # Nothing may await between finding this unset and clearing `_draining`, or
            # a call in between would be lost.
            while self._drain_again:
                self._drain_again = False
                await self._upload_pending()
        finally:
            self._draining = False

    async def _upload_pending(self) -> None:
        """Upload the oldest pending PGN until none is left, or the instance refuses the
        worker's protocol version."""
        try:
            while (batch_id := await self._pending.oldest()) is not None:
                await self._upload(batch_id)
                await self._pending.remove(batch_id)
        except InstanceProblem as problem:  # upgrade-required: kept for after the upgrade
            logger.warning("PGN uploads wait until the worker is upgraded: %s", problem.detail)

    async def _upload(self, batch_id: int) -> None:
        async def send() -> bool:
            body = await self._pending.read(batch_id)
            if body is None:  # evicted while backing off, or unreadable
                return False
            await self._instance.upload_pgn(batch_id, body)
            return True

        try:
            if await deliver(batch_id, "PGN upload", send):
                logger.info("Batch %d: uploaded its PGN", batch_id)
        except InstanceProblem as problem:
            if problem.type == ProblemType.UPGRADE_REQUIRED:
                raise
            logger.warning("Batch %d: PGN not uploaded: %s", batch_id, problem)
