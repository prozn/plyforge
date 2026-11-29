"""The worker loop: say hello, then ask for a Batch, build, play and report, forever."""

import logging
import platform
import sys
from importlib.metadata import version
from typing import TYPE_CHECKING

import anyio
import httpx

from plyforge_protocol import Capabilities, Hello, ProblemType, Welcome
from plyforge_worker.builds import BuildError, build_engine
from plyforge_worker.fastchess import ensure_fastchess, release_for_this_machine
from plyforge_worker.games import GamesError, PairTally, play
from plyforge_worker.instance import InstanceClient, InstanceProblem

if TYPE_CHECKING:
    from pathlib import Path

    from plyforge_protocol import Batch
    from plyforge_worker.config import WorkerConfig

logger = logging.getLogger(__name__)

WORKER_VERSION = version("plyforge-worker")
# Seconds between progress reports while fastchess plays.
REPORT_INTERVAL = 30.0
# Waits after a failure, before asking for work again.
_RETRY_SECONDS = 30.0
_MAX_BACKOFF_SECONDS = 300.0
# Problems that no retry can fix: the worker stops.
FATAL_PROBLEMS = frozenset({ProblemType.TOKEN_REVOKED, ProblemType.UPGRADE_REQUIRED})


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
        last_report = anyio.current_time()

        async def on_pair(tally: PairTally) -> bool:
            nonlocal last_report
            if anyio.current_time() - last_report < REPORT_INTERVAL:
                return True
            last_report = anyio.current_time()
            reply = await self._instance.report(batch.id, tally.report())
            return reply.action == "continue"

        tally = await play(fastchess, batch, dev, base, on_pair)
        await self._instance.report(batch.id, tally.report())
        logger.info("Batch %d: done, %d pairs", batch.id, sum(tally.pentanomial))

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
