"""The worker loop: say hello, then ask for a Batch, build, play and report, forever."""

import contextlib
import gzip
import logging
import time
from http import HTTPStatus
from importlib.metadata import version
from typing import TYPE_CHECKING

import anyio
import httpx2

from plyforge_protocol import (
    BuildFailure,
    Failure,
    FileFailure,
    Hello,
    PlayBatch,
    ProblemType,
    UsedCompiler,
    Welcome,
    choose_compiler,
)
from plyforge_worker.bench import bench_engines
from plyforge_worker.builds import BuildError, build_engine
from plyforge_worker.fastchess import ensure_fastchess, release_for_this_machine
from plyforge_worker.files import DEFAULT_FILE_CACHE_BYTES, FileCache, FileError, file_cache_dir
from plyforge_worker.games import (
    GamesError,
    PairTally,
    PerturbationTally,
    fastchess_command,
    play,
)
from plyforge_worker.instance import InstanceClient, InstanceProblem
from plyforge_worker.pgns import kept_games

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
    from pathlib import Path

    from anyio.abc import TaskGroup

    from plyforge_protocol import Batch, BuildSpec, Disabled, Perturbation, ReportReply, Side
    from plyforge_worker.capabilities import Machine
    from plyforge_worker.config import WorkerConfig

logger = logging.getLogger(__name__)

WORKER_VERSION = version("plyforge-worker")
# Seconds between progress reports while fastchess plays. A Perturbation of an SPSA
# Batch is reported as soon as it is whole.
REPORT_INTERVAL = 30.0
# How often the worker probes its machine again between Batches, saying hello again
# when its Capabilities changed.
REPROBE_SECONDS = 600.0
# Waits after a failure, before asking for work again.
_RETRY_SECONDS = 30.0
_MAX_BACKOFF_SECONDS = 300.0
# A report is retried soon at first: a lost answer or a restart is usually brief.
_FIRST_REPORT_RETRY_SECONDS = 0.1
# Problems that no retry can fix: the worker stops.
FATAL_PROBLEMS = frozenset({ProblemType.TOKEN_REVOKED, ProblemType.UPGRADE_REQUIRED})
# Problems that mean the Batch is no longer this worker's: it drops the Batch.
BATCH_GONE = frozenset({ProblemType.LEASE_EXPIRED, ProblemType.BATCH_NOT_FOUND})


# A PGN file fastchess writes for one run, and the tally of the pairs it played.
type PgnRun = tuple[PairTally, Path]


def _reported_pgn(runs: list[PgnRun], reported: set[int]) -> bytes | None:
    """The games of the `reported` pairs, from the runs' PGN files, as one gzip PGN;
    None if there are none."""
    text = "".join(
        kept_games(path.read_text(errors="replace"), pairs.games_of(reported))
        for pairs, path in runs
        if path.is_file()
    )
    return gzip.compress(text.encode()) if text else None


def _log_disabled(disabled: Disabled, wait: float | None = None) -> None:
    """Say that the instance disabled this worker, by whom and why, which only someone
    re-enabling it there undoes."""
    then = f"; asking again in {wait / 60:.0f} min" if wait is not None else ""
    logger.warning("This worker is disabled by %s: %s%s", disabled.by, disabled.reason, then)


def _retryable(problem: InstanceProblem) -> bool:
    """Whether the instance may take the same call later: it is busy or failing."""
    return (
        problem.status == HTTPStatus.TOO_MANY_REQUESTS
        or problem.status >= HTTPStatus.INTERNAL_SERVER_ERROR
    )


def _compiled(compilers: Mapping[Side, UsedCompiler]) -> dict[str, UsedCompiler | None]:
    """The `Compiled` fields of a message about a Batch's builds."""
    return {"dev_compiler": compilers.get("dev"), "base_compiler": compilers.get("base")}


def _listed(tools: Mapping[str, str]) -> str:
    """Tools and their versions, such as `git 2.53.0, gcc 15.2.0`."""
    return ", ".join(f"{name} {version}" for name, version in tools.items()) or "no tools"


def _no_compiler(spec: BuildSpec, machine: Machine) -> str:
    wanted = " or ".join(str(c) for c in spec.compilers)
    flags = f" seeing {', '.join(spec.cpu_flags)}" if spec.cpu_flags else ""
    return (
        f"No accepted compiler: the Build profile wants {wanted}{flags}; this worker has "
        f"{_listed(machine.capabilities.tools)}"
    )


async def _play_games(
    batch: Batch,
    tally: PairTally | PerturbationTally,
    stop: anyio.Event,
    report_now: Callable[[], None],
    run: Callable[[Perturbation | None, PairTally], Awaitable[None]],
) -> None:
    """Play the Batch with `run`: once, or once per Perturbation of an SPSA Batch, in
    order, until `stop` is set or one is cut short. `report_now` is called as each
    Perturbation is whole."""
    if isinstance(tally, PairTally):
        await run(None, tally)
        return
    for perturbation in batch.perturbations:
        if stop.is_set():
            return
        pairs = PairTally(pair_start=perturbation.pair_start)
        await run(perturbation, pairs)
        if not tally.add(perturbation, pairs):
            if not stop.is_set():
                logger.warning(
                    "Batch %d: fastchess ended Perturbation %d after %d of its %d pairs",
                    batch.id,
                    perturbation.id,
                    len(pairs.finished),
                    perturbation.pair_count,
                )
            return
        report_now()


class Worker:
    def __init__(  # noqa: PLR0913  # the last three are keyword-only, with defaults
        self,
        config: WorkerConfig,
        *,
        http: httpx2.AsyncClient,
        home: Path,
        probe: Callable[[], Awaitable[Machine]],
        fastchess: Path | None = None,
        file_cache_bytes: int = DEFAULT_FILE_CACHE_BYTES,
    ) -> None:
        """`probe` finds what the machine can do. `fastchess` is a binary to use in place
        of the pinned release. The file cache holds at most `file_cache_bytes`."""
        self._config = config
        self._http = http
        self._instance = InstanceClient(http, config)
        self._home = home
        self._probe = probe
        self._machine: Machine | None = None
        self._probed_at = 0.0
        # How often to probe the machine again between Batches.
        self.reprobe_seconds = REPROBE_SECONDS
        # Seconds between progress reports while a Batch plays.
        self.report_interval = REPORT_INTERVAL
        self._fastchess = fastchess
        self._files = FileCache(file_cache_dir(home), file_cache_bytes)
        self._retry_after = _RETRY_SECONDS
        # Where fastchess writes a Batch's PGNs, and the uploads running in the
        # background while the worker plays on.
        self._pgn_dir = home / "pgns"
        self._uploads: TaskGroup | None = None

    @contextlib.asynccontextmanager
    async def uploading(self) -> AsyncGenerator[None]:
        """Upload PGNs in the background during the block, and wait for those still
        going at its end. Outside it, each upload holds up the worker until it is in."""
        async with anyio.create_task_group() as uploads:
            self._uploads = uploads
            try:
                yield
            finally:
                self._uploads = None

    async def _probe_machine(self) -> Machine:
        self._probed_at = time.monotonic()
        return await self._probe()

    async def hello(self, machine: Machine | None = None) -> Welcome:
        """Say hello with the Capabilities `machine` gives, probing it if not given."""
        machine = machine or await self._probe_machine()
        welcome = await self._instance.hello(
            Hello(name=self._config.name, version=WORKER_VERSION, capabilities=machine.capabilities)
        )
        self._machine = machine
        self._retry_after = welcome.retry_after
        logger.info("Said hello: %s", _listed(machine.capabilities.tools))
        return welcome

    async def _current_machine(self) -> Machine:
        """The machine as last probed, probing again when that is due and saying hello
        again if its Capabilities changed. Only between Batches: a hello is a restart,
        which clears the worker's Blocks."""
        if self._machine is None:
            await self.hello()
        elif time.monotonic() - self._probed_at >= self.reprobe_seconds:
            machine = await self._probe_machine()
            if machine.capabilities != self._machine.capabilities:
                logger.info("The machine's Capabilities changed; saying hello again")
                await self.hello(machine)
            else:
                self._machine = machine
        if self._machine is None:  # hello sets it
            raise RuntimeError("no Capabilities after hello")
        return self._machine

    async def work_once(self) -> float | None:
        """Play one Batch. With no work, returns how long to wait before asking again."""
        await self._current_machine()
        offer = await self._instance.request_batch()
        if offer.batch is None:
            wait = offer.retry_after or self._retry_after
            if offer.disabled is not None:
                _log_disabled(offer.disabled, wait)
            return wait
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
        tally = (
            PerturbationTally() if batch.perturbations else PairTally(pair_start=batch.pair_start)
        )
        stop = anyio.Event()
        played = anyio.Event()
        # Set to report before the interval is up, and when play is over.
        wake = anyio.Event()
        dropped = False
        refused: InstanceProblem | None = None
        pgn_runs: list[PgnRun] = []
        # The pairs the instance last accepted as finished: their games are uploaded,
        # even when a later report is refused, as after a pause. `_report` keeps it.
        reported: set[int] = set()

        def report_now() -> None:
            wake.set()

        async def report_regularly() -> None:
            nonlocal dropped, refused, wake
            while True:
                with anyio.move_on_after(self.report_interval):
                    await wake.wait()
                if played.is_set():
                    return
                # Before the report, so a Perturbation finished during it wakes the next.
                wake = anyio.Event()
                try:
                    reply = await self._report(batch, tally, reported)
                except InstanceProblem as problem:
                    refused = problem
                    stop.set()
                    return
                if reply is None or reply.action != "continue":
                    dropped = reply is None
                    stop.set()
                    return

        # Reports run beside the downloads, builds and games from the start, so the
        # lease stays alive however long a build or a pair takes, and a slow retry
        # never holds up fastchess. A report in flight is never cancelled: it finishes
        # before the final one. Errors are kept and raised once reporting stopped.
        failure: Exception | None = None
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(report_regularly)
            try:
                if not await self._build_and_play(batch, tally, stop, report_now, pgn_runs):
                    dropped = True
            except Exception as error:  # raised below, outside the task group
                failure = error
            played.set()
            wake.set()
        reply = None
        try:
            if refused is not None:
                raise refused
            # The pairs finished before a failure count too.
            if not dropped and (failure is None or tally.finished):
                reply = await self._report(batch, tally, reported)
                if reply is not None and failure is None:
                    logger.info("Batch %d: done, %d pairs", batch.id, len(tally.finished))
        finally:
            await self._send_pgn(batch, pgn_runs, reported)
        if failure is not None:
            raise failure

    async def _send_pgn(self, batch: Batch, runs: list[PgnRun], reported: set[int]) -> None:
        """Upload the games of the `reported` pairs in the background, and remove the
        Batch's PGN files. A file that can't be read or removed only leaves a gap in
        the test's PGNs, never a reason to stop."""
        body = None
        try:
            if reported:
                body = await anyio.to_thread.run_sync(_reported_pgn, runs, reported)
        except OSError as error:
            logger.warning("Batch %d: can't read its PGN: %s", batch.id, error)
        finally:
            for _, path in runs:
                try:
                    path.unlink(missing_ok=True)
                except OSError as error:
                    logger.warning("Batch %d: can't remove %s: %s", batch.id, path, error)
        if body is None:
            return
        if self._uploads is None:
            await self._upload_pgn(batch, body)
        else:
            self._uploads.start_soon(self._upload_pgn, batch, body)

    def _pgnout(self, batch: Batch, run: int) -> Path | None:
        """A fresh PGN file for one fastchess run of the Batch, or None, to play without
        one, when it can't be made."""
        path = self._pgn_dir / f"{batch.id}-{run}.pgn"
        try:
            self._pgn_dir.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)  # fastchess appends
        except OSError as error:
            logger.warning("Batch %d: playing without a PGN: %s", batch.id, error)
            return None
        return path

    async def _upload_pgn(self, batch: Batch, body: bytes) -> None:
        """Upload a Batch's PGN, retrying for as long as the instance can't take it. A
        refusal only leaves a gap in the test's PGNs."""

        async def send() -> bool:
            await self._instance.upload_pgn(batch.id, body)
            return True

        try:
            if await self._deliver(batch, "PGN upload", send):
                logger.info("Batch %d: uploaded its PGN", batch.id)
        except InstanceProblem as problem:
            logger.warning("Batch %d: PGN not uploaded: %s", batch.id, problem)

    async def _build_and_play(
        self,
        batch: Batch,
        tally: PairTally | PerturbationTally,
        stop: anyio.Event,
        report_now: Callable[[], None],
        pgn_runs: list[PgnRun],
    ) -> bool:
        """Fetch the Batch's files, build both engines, bench them and play the Batch at
        the time control the instance scales to the bench, calling `report_now` as each
        Perturbation of an SPSA Batch is whole. A Batch whose test saves PGNs adds each
        fastchess run's PGN file to `pgn_runs`. Returns False when the Batch is no
        longer this worker's: it is Blocked from the test, or the lease ran out."""
        files: dict[str, Path] = {}
        if batch.files:
            fetched = await self._fetch_files(batch, stop)
            if isinstance(fetched, FileFailure):
                await self._send_failure(batch, "file failure", fetched)
                return False
            if stop.is_set():  # a report during the download said stop
                return True
            files = fetched
        return await self._build_bench_and_play(
            batch, tally, stop, report_now, files=files, pgn_runs=pgn_runs
        )

    async def _build_bench_and_play(  # noqa: PLR0913  # `_build_and_play`'s, and the Batch's files
        self,
        batch: Batch,
        tally: PairTally | PerturbationTally,
        stop: anyio.Event,
        report_now: Callable[[], None],
        *,
        files: Mapping[str, Path],
        pgn_runs: list[PgnRun],
    ) -> bool:
        """`_build_and_play` once the Batch's files are in the cache, at `files` by
        SHA-256."""
        fastchess = self._fastchess or await ensure_fastchess(
            self._home / "cache", self._http, release_for_this_machine()
        )
        # As probed before asking for the Batch: never a hello while holding one.
        machine = self._machine
        if machine is None:
            raise RuntimeError("a Batch before hello")
        compilers: dict[Side, UsedCompiler] = {}
        engines = await self._build_both(batch, machine, compilers, files)
        if engines is None:
            return False
        dev, base = engines
        if stop.is_set():
            return True
        cpus = machine.capabilities.cpu_list
        if cpus is not None and batch.concurrency > len(cpus):
            logger.warning(
                "Batch %d: %d game slots on %d CPUs; slots will share CPUs",
                batch.id,
                batch.concurrency,
                len(cpus),
            )
        report = (await bench_engines(dev, base, batch.concurrency, cpus)).model_copy(
            update=_compiled(compilers)
        )
        try:
            reply = await self._instance.bench(batch.id, report)
        except InstanceProblem as problem:
            self._drop(batch, problem)
            return False
        if not isinstance(reply, PlayBatch):
            if reply.disabled is not None:
                _log_disabled(reply.disabled)
            logger.warning("Batch %d: not played; the instance said stop", batch.id)
            return False
        if stop.is_set():  # a report during the bench said the test is done
            return True
        logger.info(
            "Batch %d: NPS factor %.3f, playing at %s", batch.id, reply.nps_factor, reply.tc
        )

        async def run(perturbation: Perturbation | None, pairs: PairTally) -> None:
            """Play the Batch's pairs, or only the Perturbation's, into `pairs`."""
            pgnout = self._pgnout(batch, len(pgn_runs)) if batch.save_pgns else None
            if pgnout is not None:
                pgn_runs.append((pairs, pgnout))
            command = fastchess_command(
                fastchess,
                batch,
                (dev, base),
                reply.tc,
                machine.syzygy_path,
                book=None if batch.book is None else files[batch.book.sha256],
                affinity=cpus,
                perturbation=perturbation,
                pgnout=pgnout,
            )
            count = batch.pair_count if perturbation is None else perturbation.pair_count
            await play(command, count, pairs, stop, cpus=cpus)

        await _play_games(batch, tally, stop, report_now, run)
        return True

    async def _build_both(
        self,
        batch: Batch,
        machine: Machine,
        compilers: dict[Side, UsedCompiler],
        files: Mapping[str, Path],
    ) -> tuple[Path, Path] | None:
        """Dev's and Base's engines, each with its Network from `files`, or None if either
        failed to build. `compilers` gets the compiler each side was built, or tried to
        be built, with."""
        dev = await self._build(batch, "dev", machine, compilers, files)
        if dev is None:
            return None
        base = await self._build(batch, "base", machine, compilers, files)
        return None if base is None else (dev, base)

    async def _build(
        self,
        batch: Batch,
        side: Side,
        machine: Machine,
        compilers: dict[Side, UsedCompiler],
        files: Mapping[str, Path],
    ) -> Path | None:
        """Build one side's engine with the first compiler its Build profile accepts that
        this worker has. When the build fails, tell the instance, which Blocks this worker
        from the test, and return None: the build is never retried here."""
        spec = batch.dev if side == "dev" else batch.base
        compiler = choose_compiler(spec.compilers, machine.capabilities, spec.cpu_flags)
        try:
            if compiler is None:
                raise BuildError(_no_compiler(spec, machine), "")
            compilers[side] = compiler
            tool = machine.toolchain.tools[compiler.compiler]
            return await build_engine(spec, self._home, str(compiler), tool.make_vars, files)
        except BuildError as error:
            logger.error("Batch %d: %s build failed: %s\n%s", batch.id, side, error, error.log)
            failure = BuildFailure(
                failed=side, error=str(error)[:500], log=error.log, **_compiled(compilers)
            )
        await self._send_failure(batch, "build failure", failure)
        return None

    async def _fetch_files(self, batch: Batch, stop: anyio.Event) -> dict[str, Path] | FileFailure:
        """Fetch the Batch's files into the file cache, giving up as soon as `stop` is
        set: the test stopped or the lease ran out. A part-downloaded file is resumed
        next time. Returns where each file is in the cache, empty when `stop` cut the
        fetch short, or what went wrong if a file's hash didn't match or the instance
        doesn't hold it; a transfer that breaks off is retried until it is done.
        Raises InstanceProblem when the instance refuses the worker itself."""
        paths: dict[str, Path] = {}
        failure: FileFailure | None = None
        refused: InstanceProblem | None = None
        async with anyio.create_task_group() as tasks:

            async def give_up_on_stop() -> None:
                await stop.wait()
                tasks.cancel_scope.cancel()

            tasks.start_soon(give_up_on_stop)
            try:
                paths = await self._files.fetch(batch.files, self._instance)
            except FileError as error:
                logger.error("Batch %d: file %s failed: %s", batch.id, error.sha256, error)
                detail = str(error).replace("\x00", "\ufffd")[:500] or "the download failed"
                failure = FileFailure(file=error.sha256, error=detail)
            except InstanceProblem as problem:  # raised below, outside the task group
                refused = problem
            tasks.cancel_scope.cancel()
        if refused is not None:
            raise refused
        if failure is not None:
            return failure
        return paths

    async def _send_failure(self, batch: Batch, what: str, failure: Failure) -> None:
        """Tell the instance, which Blocks this worker from the test. The failure is sent
        until the instance takes it, before the worker asks for any other work:
        otherwise it could be handed the same Batch again."""
        if await self._deliver(batch, what, lambda: self._instance.failure(batch.id, failure)):
            logger.warning("Batch %d: not played; Blocked from test %d", batch.id, batch.test_id)

    @staticmethod
    def _drop(batch: Batch, problem: InstanceProblem) -> None:
        """Drop the Batch if the instance says it is no longer this worker's; otherwise
        raise the problem."""
        if problem.type not in BATCH_GONE:
            raise problem
        logger.warning("Batch %d: dropped, %s", batch.id, problem.detail)

    async def _report(
        self, batch: Batch, tally: PairTally | PerturbationTally, reported: set[int]
    ) -> ReportReply | None:
        """Send the cumulative report, retrying for as long as the instance can't take it,
        and once it is accepted make `reported` the pairs it finished.

        Returns None when the Batch is no longer this worker's, such as after its lease
        ran out: its unfinished pairs are someone else's now.
        """
        report = tally.report()
        finished = set(tally.finished)
        reply = await self._deliver(
            batch, "report", lambda: self._instance.report(batch.id, report)
        )
        if reply is not None:
            reported.clear()
            reported.update(finished)
            if reply.disabled is not None:
                _log_disabled(reply.disabled)
        return reply

    async def _deliver[T](
        self, batch: Batch, what: str, send: Callable[[], Awaitable[T]]
    ) -> T | None:
        """`send()`'s answer, retrying with backoff for as long as the instance can't
        take the call: it can't be reached, or it is busy or failing.

        Returns None when the Batch is no longer this worker's, such as after its lease
        ran out. Raises any other problem.
        """
        backoff = _FIRST_REPORT_RETRY_SECONDS
        while True:
            try:
                return await send()
            except InstanceProblem as problem:
                if problem.type in BATCH_GONE:
                    logger.warning("Batch %d: dropped, %s", batch.id, problem.detail)
                    return None
                if not _retryable(problem):
                    raise
                logger.warning("Batch %d: %s failed (%s); retrying", batch.id, what, problem)
            except httpx2.TransportError as error:
                logger.warning("Batch %d: can't reach the instance (%s); retrying", batch.id, error)
            await anyio.sleep(backoff)
            backoff = min(backoff * 2, _MAX_BACKOFF_SECONDS)

    async def run(self) -> None:
        """Work until the instance refuses the worker for good."""
        async with self.uploading():
            await self._work_forever()

    async def _work_forever(self) -> None:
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
            except httpx2.TransportError as error:
                logger.warning("Can't reach the instance (%s); retrying in %.0fs", error, backoff)
                wait, backoff = backoff, min(backoff * 2, _MAX_BACKOFF_SECONDS)
            except GamesError as error:
                logger.error("%s\n%s", error, error.log)  # the log is the detail
                wait = self._retry_after
            if wait:
                await anyio.sleep(wait)
