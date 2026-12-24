"""Sharing the worker's CPUs out to Lanes, each playing one Batch at a time (ADR 0008)."""

import logging
from typing import TYPE_CHECKING

import anyio
import httpx2

from plyforge_protocol import BatchOffer, CpuSet, ProblemType
from plyforge_worker.games import GamesError
from plyforge_worker.instance import InstanceProblem

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from anyio.abc import TaskGroup

    from plyforge_protocol import Batch, DatagenBatch

logger = logging.getLogger(__name__)

# Refusals of the worker itself, whatever its Lanes play.
_OF_THE_WORKER = frozenset(
    {ProblemType.TOKEN_REVOKED, ProblemType.UPGRADE_REQUIRED, ProblemType.HELLO_REQUIRED}
)


def _others_may_play_on(error: Exception) -> bool:
    """Whether the worker's other Lanes may play on after `error`: its fastchess failed,
    the instance couldn't be reached, or it refused that one call."""
    if isinstance(error, InstanceProblem):
        return error.type not in _OF_THE_WORKER
    return isinstance(error, GamesError | httpx2.TransportError)


class Lanes:
    """The Lanes of a worker from when all its CPUs are free until they all are again.

    One request at a time asks for a Batch on every CPU no Lane plays on; the instance
    says which of them it takes. As soon as a Lane's Batch is done its CPUs are asked
    for again, without waiting for the other Lanes. Steps that need the whole worker
    free, such as saying hello, belong between one `work` and the next: while one is
    due, Lanes that finish aren't given more."""

    def __init__(
        self,
        cpus: CpuSet,
        *,
        request: Callable[[CpuSet, list[int]], Awaitable[BatchOffer]],
        play: Callable[[Batch | DatagenBatch], Awaitable[None]],
        step_due: Callable[[], Awaitable[bool]],
        rest_seconds: float,
    ) -> None:
        """`request(free, playing)` asks the instance for a Batch on the `free` CPUs, naming
        the Batches `playing` on the others by ID, and `play` plays one.
        `step_due` is asked before each lease beside a playing Lane, and may take a while.
        `rest_seconds` is how long to wait after a failure, or after an offer with no
        Batch that doesn't say."""
        self._cpus = cpus
        self._request = request
        self._play = play
        self._step_due = step_due
        self._rest_seconds = rest_seconds
        # Each Batch being played and its Lane's CPUs.
        self._lanes: dict[int, CpuSet] = {}
        # Set when a Lane is done, and replaced before each look at which CPUs are free.
        self._lane_done = anyio.Event()
        # What went wrong with the worker as a whole: no more is leased.
        self._failure: Exception | None = None

    async def work(self) -> float | None:
        """Lease and play Batches until every CPU is free again. With no work at all,
        returns how long to wait before asking again.

        Once every Lane is done, raises what failed the whole worker, or the only Lane
        playing. A Lane that fails beside others rests its CPUs instead."""
        async with anyio.create_task_group() as tasks:
            wait = await self._keep_playing(tasks)
        if self._failure is not None:
            raise self._failure
        return wait

    async def _keep_playing(self, tasks: TaskGroup) -> float | None:
        played = False
        while True:
            self._lane_done = anyio.Event()
            if played and not self._lanes:
                return None
            wait = None
            if (
                self._free() is not None
                and await self._may_lease()
                # Again: more Lanes may be done by now.
                and (free := self._free()) is not None
            ):
                offer = await self._ask(free)
                if offer.batch is not None:
                    played = True
                    self._lanes[offer.batch.id] = offer.batch.lane
                    tasks.start_soon(self._play_lane, offer.batch)
                    continue
                wait = offer.retry_after or self._rest_seconds
                if not played:
                    return wait
            with anyio.move_on_after(wait):
                await self._lane_done.wait()

    def _free(self) -> CpuSet | None:
        """The CPUs no Lane plays on, in the worker's order; None if there are none."""
        threads = self._cpus.threads - sum(lane.threads for lane in self._lanes.values())
        if threads <= 0:
            return None
        if self._cpus.cpu_list is None:
            return CpuSet(threads=threads)
        taken = {cpu for lane in self._lanes.values() for cpu in lane.cpu_list or ()}
        free = [cpu for cpu in self._cpus.cpu_list if cpu not in taken]
        return CpuSet(threads=len(free), cpu_list=free)

    async def _may_lease(self) -> bool:
        if self._failure is None and self._lanes:
            try:
                return not await self._step_due()
            except Exception as error:  # raised by `work` once every Lane is done
                self._fail(error)
        return self._failure is None

    async def _ask(self, free: CpuSet) -> BatchOffer:
        try:
            return await self._request(free, list(self._lanes))
        except Exception as error:  # raised by `work` once every Lane is done
            if self._lanes and _others_may_play_on(error):
                logger.warning("Can't ask for a Batch (%s); asking again later", error)
            else:
                self._fail(error)
            return BatchOffer()

    async def _play_lane(self, batch: Batch | DatagenBatch) -> None:
        try:
            await self._play(batch)
        except Exception as error:  # raised by `work` once every Lane is done
            if len(self._lanes) > 1 and _others_may_play_on(error):
                detail = f"\n{error.log}" if isinstance(error, GamesError) else ""
                logger.error("Batch %d: %s%s", batch.id, error, detail)
                await anyio.sleep(self._rest_seconds)
            else:
                self._fail(error)
        finally:
            del self._lanes[batch.id]
            self._lane_done.set()

    def _fail(self, error: Exception) -> None:
        """Lease no more, and have `work` raise `error`, or the first of several."""
        if self._failure is None:
            self._failure = error
        else:
            logger.error("%s", error)
