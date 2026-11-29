"""The worker loop: say hello, then ask for a Batch, build, play and report, forever."""

import logging
import platform
import sys
from http import HTTPStatus
from importlib.metadata import version
from typing import TYPE_CHECKING

import anyio
import httpx

from plyforge_protocol import Capabilities, Hello, ProblemType, Welcome
from plyforge_worker.builds import BuildError, build_engine
from plyforge_worker.fastchess import ensure_fastchess, release_for_this_machine
from plyforge_worker.games import GamesError, PairTally, fastchess_command, play
from plyforge_worker.instance import InstanceClient, InstanceProblem

if TYPE_CHECKING:
    from pathlib import Path

    from plyforge_protocol import Batch, ReportReply
    from plyforge_worker.config import WorkerConfig

logger = logging.getLogger(__name__)

WORKER_VERSION = version("plyforge-worker")
# Seconds between progress reports while fastchess plays.
REPORT_INTERVAL = 30.0
# Waits after a failure, before asking for work again.
_RETRY_SECONDS = 30.0
_MAX_BACKOFF_SECONDS = 300.0
# A report is retried soon at first: a lost answer or a restart is usually brief.
_FIRST_REPORT_RETRY_SECONDS = 0.1
# Problems that no retry can fix: the worker stops.
FATAL_PROBLEMS = frozenset({ProblemType.TOKEN_REVOKED, ProblemType.UPGRADE_REQUIRED})
# Problems that mean the Batch is no longer this worker's: it drops the Batch.
BATCH_GONE = frozenset({ProblemType.LEASE_EXPIRED, ProblemType.BATCH_NOT_FOUND})


class Worker:
    def __init__(
        self,
        config: WorkerConfig,
        *,
        http: httpx.AsyncClient,
        home: Path,
        threads: int,
        fastchess: Path | None = None,
    ) -> None:
        """`fastchess` is a binary to use in place of the pinned release."""
        self._config = config
        self._http = http
        self._instance = InstanceClient(http, config)
        self._home = home
        self._threads = threads
        self._fastchess = fastchess
        self._retry_after = _RETRY_SECONDS

    async def hello(self) -> Welcome:
        welcome = await self._instance.hello(
            Hello(
                name=self._config.name,
                version=WORKER_VERSION,
                capabilities=Capabilities(
                    os=sys.platform, arch=platform.machine(), threads=self._threads
                ),
            )
        )
        self._retry_after = welcome.retry_after
        return welcome

    async def work_once(self) -> float | None:
        """Play one Batch. With no work, returns how long to wait before asking again."""
        offer = await self._instance.request_batch()
        if offer.batch is None:
            return offer.retry_after or self._retry_after
        await self._play(offer.batch)
        return None

    async def _play(self, batch: Batch) -> None:
        logger.info(
            "Batch %d: test %d, pairs %d-%d",
            batch.id,
            batch.test_id,
            batch.pair_start,
            batch.pair_start + batch.pair_count - 1,
        )
        fastchess = self._fastchess or await ensure_fastchess(
            self._home / "cache", self._http, release_for_this_machine()
        )
        dev = await build_engine(batch.dev, self._home)
        base = await build_engine(batch.base, self._home)
        tally = PairTally(pair_start=batch.pair_start)
        stop = anyio.Event()
        dropped = False

        async def report_regularly() -> None:
            nonlocal dropped
            while True:
                await anyio.sleep(REPORT_INTERVAL)
                reply = await self._report(batch, tally)
                if reply is None or reply.action != "continue":
                    dropped = reply is None
                    stop.set()
                    return

        # Reports run beside the games, so a slow pair or a long retry never holds up
        # fastchess, and the lease is kept alive however long a pair takes.
        failure: GamesError | None = None
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(report_regularly)
            try:
                await play(fastchess_command(fastchess, batch, dev, base), batch, tally, stop)
            except GamesError as error:
                failure = error
            tasks.cancel_scope.cancel()
        if failure is not None:
            raise failure
        if not dropped and await self._report(batch, tally) is not None:
            logger.info("Batch %d: done, %d pairs", batch.id, len(tally.finished))

    async def _report(self, batch: Batch, tally: PairTally) -> ReportReply | None:
        """Send the cumulative report, retrying for as long as the instance can't take it.

        Returns None when the Batch is no longer this worker's, such as after its lease
        ran out: its unfinished pairs are someone else's now.
        """
        report = tally.report()
        backoff = _FIRST_REPORT_RETRY_SECONDS
        while True:
            try:
                return await self._instance.report(batch.id, report)
            except InstanceProblem as problem:
                if problem.type in BATCH_GONE:
                    logger.warning("Batch %d: dropped, %s", batch.id, problem.detail)
                    return None
                if problem.status < HTTPStatus.INTERNAL_SERVER_ERROR:
                    raise
                logger.warning("Batch %d: report failed (%s); retrying", batch.id, problem)
            except httpx.TransportError as error:
                logger.warning("Batch %d: can't reach the instance (%s); retrying", batch.id, error)
            await anyio.sleep(backoff)
            backoff = min(backoff * 2, _MAX_BACKOFF_SECONDS)

    async def run(self) -> None:
        """Work until the instance refuses the worker for good."""
        greeted = False
        backoff = 1.0
        while True:
            wait: float | None
            try:
                if not greeted:
                    await self.hello()
                    greeted = True
                wait = await self.work_once()
                backoff = 1.0
            except InstanceProblem as problem:
                if problem.type in FATAL_PROBLEMS:
                    raise
                logger.warning("The instance refused a call: %s", problem)
                greeted = problem.type != ProblemType.HELLO_REQUIRED
                wait = self._retry_after
            except httpx.TransportError as error:
                logger.warning("Can't reach the instance (%s); retrying in %.0fs", error, backoff)
                wait, backoff = backoff, min(backoff * 2, _MAX_BACKOFF_SECONDS)
            except (BuildError, GamesError) as error:
                logger.error("%s\n%s", error, error.log)  # the log is the detail
                wait = self._retry_after
            if wait:
                await anyio.sleep(wait)
