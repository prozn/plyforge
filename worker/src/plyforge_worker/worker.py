"""The worker loop: say hello, then ask for Batches, build, play and report, forever.

Each Batch is played by a Lane, on the CPUs its lease names; several play at once on an
SPSA test. What the worker's Lanes share, such as engine builds, the fastchess binary and
the file cache, lives outside them, and `lanes` shares the CPUs out.
"""

import contextlib
import gzip
import logging
import shutil
import time
from dataclasses import dataclass, field
from importlib.metadata import version
from typing import TYPE_CHECKING, NoReturn

import anyio
import httpx2

from plyforge_protocol import (
    BuildFailure,
    CpuSet,
    DatagenBatch,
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
from plyforge_worker.builds import BuildError, EngineBuilds
from plyforge_worker.delivery import BATCH_GONE, MAX_BACKOFF_SECONDS, deliver
from plyforge_worker.fastchess import FastchessBinary
from plyforge_worker.files import DEFAULT_FILE_CACHE_BYTES, FileCache, FileError, file_cache_dir
from plyforge_worker.games import GamesError, PairTally, Part, fastchess_command, play, tally_for
from plyforge_worker.instance import InstanceClient, InstanceProblem
from plyforge_worker.lanes import Lanes
from plyforge_worker.pgns import kept_games
from plyforge_worker.update import RelaunchError, relaunch
from plyforge_worker.uploads import PgnUploader

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
    from pathlib import Path

    from plyforge_protocol import (
        Batch,
        BatchOffer,
        BuildSpec,
        Disabled,
        Perturbation,
        ReportReply,
        Side,
    )
    from plyforge_worker.capabilities import Machine
    from plyforge_worker.config import WorkerConfig
    from plyforge_worker.games import BatchTally, RunTime

logger = logging.getLogger(__name__)

WORKER_VERSION = version("plyforge-worker")
# Seconds between progress reports while fastchess plays. A Perturbation of an SPSA
# Batch is reported as soon as it is whole, as the reply gives the next one.
REPORT_INTERVAL = 30.0
# How often the worker probes its machine again, before its next lease, saying hello
# again once no Lane plays when its Capabilities changed.
REPROBE_SECONDS = 600.0
# Waits after a failure, before asking for work again.
_RETRY_SECONDS = 30.0
# How long a worker whose protocol version the instance refuses waits before asking
# again, when it doesn't relaunch as the instance's version: well within the default
# 5 minutes after which an instance counts a worker offline, so it shows as needing an
# upgrade rather than going offline between calls.
UPGRADE_RETRY_SECONDS = 120.0
# How long after a failed relaunch as the instance's version the worker tries again.
UPDATE_RETRY_SECONDS = 3600.0
# Problems that no retry can fix: the worker stops.
FATAL_PROBLEMS = frozenset({ProblemType.TOKEN_REVOKED})


# Replaces the worker with `plyforge-worker` at the version given, or raises
# RelaunchError.
type Relaunch = Callable[[str], NoReturn]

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


def _clear_fastchess_dirs(games: Path) -> None:
    """Remove the directories fastchess played in under `games`, if any. One left behind
    only takes space, never a reason to stop."""

    def warn(_function: object, path: str, error: BaseException) -> None:
        if not isinstance(error, FileNotFoundError):
            logger.warning("Can't remove %s: %s", path, error)

    shutil.rmtree(games, onexc=warn)


def _log_disabled(disabled: Disabled, wait: float | None = None) -> None:
    """Say that the instance disabled this worker, by whom and why, which only someone
    re-enabling it there undoes."""
    then = f"; asking again in {wait / 60:.0f} min" if wait is not None else ""
    logger.warning("This worker is disabled by %s: %s%s", disabled.by, disabled.reason, then)


def _log_idle(batch: Batch, part: Part, timing: RunTime) -> None:
    """Log how much of a fastchess run's slot time went unplayed: nothing for a run
    that took no time."""
    idle = timing.idle(batch.concurrency)
    if idle is None:
        return
    logger.info(
        "Batch %d: played %s in %.1fs on %d slots, %.1fs of games: %.1f%% idle",
        batch.id,
        part.name,
        timing.wall_seconds,
        batch.concurrency,
        timing.game_seconds,
        idle * 100,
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


def _games_root(home: Path) -> Path:
    """Where fastchess plays, one directory per Batch, in the worker's home."""
    return home / "games"


@dataclass
class _BatchInPlay:
    """A Batch while the worker plays it: its tally, the event that stops play when a
    report reply or a lost lease says so, what the instance last answered, and the PGN
    files of its fastchess runs."""

    batch: Batch
    tally: BatchTally
    stop: anyio.Event = field(default_factory=anyio.Event)
    # The pairs the instance last accepted as finished: their games are uploaded, even
    # when a later report is refused, as after a pause.
    reported: set[int] = field(default_factory=set)
    # A test that saves PGNs adds each fastchess run's PGN file.
    pgn_runs: list[PgnRun] = field(default_factory=list)
    # Set to report before the interval is up, and when play is over.
    _wake: anyio.Event = field(default_factory=anyio.Event)
    # The Perturbation the last reply gave to play, for an SPSA Batch.
    _upcoming: Perturbation | None = None
    # Set, and replaced, at each reply, and when play is to stop.
    _answered: anyio.Event = field(default_factory=anyio.Event)

    @classmethod
    def of(cls, batch: Batch) -> _BatchInPlay:
        """The Batch, about to be played, with a fresh tally."""
        return cls(batch, tally_for(batch))

    def report_now(self) -> None:
        """Wake the reporter without waiting for the interval."""
        self._wake.set()

    async def until_report_due(self, interval: float) -> None:
        """Wait until `interval` seconds pass or `report_now` is called. A call from
        here on wakes the next wait, so one made during a report is not lost."""
        with anyio.move_on_after(interval):
            await self._wake.wait()
        self._wake = anyio.Event()

    def accepted(self, finished: set[int], reply: ReportReply) -> None:
        """The instance answered a report that finished the pairs `finished`."""
        self.reported = finished
        self._upcoming = reply.perturbation
        self._answer()

    def stop_playing(self) -> None:
        """Stop fastchess, and play nothing more."""
        self.stop.set()
        self._answer()

    def _answer(self) -> None:
        self._answered.set()
        self._answered = anyio.Event()

    async def _next_part(self) -> Part | None:
        """Report what is played so far and wait for the reply that takes it in, however
        long the instance can't be reached. Returns the Perturbation it gives to play
        next, or None when it gives none or play is to stop.

        A report already on its way when the last Perturbation ended doesn't count it, so
        the reply to that one is passed over: it may name the Perturbation just played."""
        self.report_now()
        while not self.stop.is_set() and self.reported != self.tally.finished:
            await self._answered.wait()
        if self.stop.is_set() or self._upcoming is None:
            return None
        return Part.of(self._upcoming)

    async def play_parts(self, run: Callable[[Part, PairTally], Awaitable[None]]) -> None:
        """Play the Batch with `run`, part by part, until all its pairs are played, `stop`
        is set or a part is cut short. An SPSA Batch's parts are its Perturbations, each
        given by the reply to the report of the one before; a plain Batch has one."""
        part: Part | None = Part.first_of(self.batch)
        while part is not None and not self.stop.is_set():
            pairs = self.tally.start(part)
            await run(part, pairs)
            if not self.tally.add(part, pairs):
                if not self.stop.is_set():
                    logger.warning(
                        "Batch %d: fastchess ended %s after %d of its %d pairs",
                        self.batch.id,
                        part.name,
                        len(pairs.finished),
                        part.pair_count,
                    )
                return
            if part.pair_start + part.pair_count == self.batch.pair_start + self.batch.pair_count:
                return  # the Batch's last pairs: its final report counts them
            part = await self._next_part()


class Shared:
    """What the Lanes of one worker share, safe for several to use at once: the instance,
    the worker's home, its file cache and engine builds, the fastchess binary, and where
    a Lane hands the PGN of the pairs it reported."""

    def __init__(  # noqa: PLR0913  # all keyword-only
        self,
        *,
        instance: InstanceClient,
        http: httpx2.AsyncClient,
        home: Path,
        files: FileCache,
        fastchess: Path | None,
        pgn_dir: Path,
        keep_pgn: Callable[[int, bytes], Awaitable[None]],
        run_clock: Callable[[], float],
    ) -> None:
        """`home` is absolute. `fastchess` is a binary to use in place of the pinned
        release, and writes its PGN files in `pgn_dir`. `keep_pgn(batch_id, body)` takes
        a Batch's reported games to upload. Each fastchess run is timed by `run_clock`,
        in seconds."""
        self.instance = instance
        self.home = home
        self.files = files
        self.builds = EngineBuilds(home)
        self.pgn_dir = pgn_dir
        self.keep_pgn = keep_pgn
        self.run_clock = run_clock
        # Seconds between progress reports while a Batch plays.
        self.report_interval = REPORT_INTERVAL
        self._fastchess = fastchess
        self._release = FastchessBinary(home / "cache", http)

    async def fastchess(self) -> Path:
        """The fastchess binary, the pinned release downloaded once for all Lanes."""
        return self._fastchess or await self._release.path()


class Lane:
    """The CPUs one Batch is leased to: it fetches the Batch's files, builds and benches
    both engines, plays its games and reports them. Its games and benches are pinned to
    `cpus`, or only counted by them where the worker can't pin. It runs on `machine`, as
    last probed when it was leased. What the worker's Lanes share is in `shared`."""

    def __init__(self, shared: Shared, machine: Machine, cpus: CpuSet) -> None:
        self._shared = shared
        self._machine = machine
        self._cpus = cpus

    async def play(self, batch: Batch) -> None:
        """Play a Batch and report it, until it is done or the instance says stop."""
        logger.info(
            "Batch %d: test %d, pairs %d-%d",
            batch.id,
            batch.test_id,
            batch.pair_start,
            batch.pair_start + batch.pair_count - 1,
        )
        playing = _BatchInPlay.of(batch)
        played = anyio.Event()
        dropped = False
        refused: InstanceProblem | None = None

        async def report_regularly() -> None:
            nonlocal dropped, refused
            while True:
                await playing.until_report_due(self._shared.report_interval)
                if played.is_set():
                    return
                try:
                    reply = await self._report(playing)
                except InstanceProblem as problem:
                    refused = problem
                    playing.stop_playing()
                    return
                if reply is None or reply.action != "continue":
                    dropped = reply is None
                    playing.stop_playing()
                    return

        # Reports run beside the downloads, builds and games from the start, so the
        # lease stays alive however long a build or a pair takes, and a slow retry
        # never holds up a running fastchess: only an SPSA Batch's next Perturbation
        # waits for its reply. A report in flight is never cancelled: it finishes
        # before the final one. Errors are kept and raised once reporting stopped.
        failure: Exception | None = None
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(report_regularly)
            try:
                if not await self._build_and_play(playing):
                    dropped = True
            except Exception as error:  # raised below, outside the task group
                failure = error
            played.set()
            playing.report_now()
        tally = playing.tally
        reply = None
        try:
            if refused is not None:
                raise refused
            # The pairs finished before a failure count too.
            if not dropped and (failure is None or tally.finished):
                reply = await self._report(playing)
                if reply is not None and failure is None:
                    logger.info("Batch %d: done, %d pairs", batch.id, len(tally.finished))
        finally:
            await self._send_pgn(batch, playing.pgn_runs, playing.reported)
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
        await self._shared.keep_pgn(batch.id, body)

    def _pgnout(self, batch: Batch, run: int) -> Path | None:
        """A fresh PGN file for one fastchess run of the Batch, or None, to play without
        one, when it can't be made."""
        path = self._shared.pgn_dir / f"{batch.id}-{run}.pgn"
        try:
            self._shared.pgn_dir.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)  # fastchess appends
        except OSError as error:
            logger.warning("Batch %d: playing without a PGN: %s", batch.id, error)
            return None
        return path

    async def _build_and_play(self, playing: _BatchInPlay) -> bool:
        """Fetch the Batch's files, build both engines, bench them and play the Batch at
        the time control the instance scales to the bench. Returns False when the Batch
        is no longer this worker's: it is Blocked from the test, or the lease ran out.
        Other Lanes never evict the Batch's files from the cache meanwhile."""
        batch, stop = playing.batch, playing.stop
        with self._shared.files.in_use(batch.files):
            files: dict[str, Path] = {}
            if batch.files:
                fetched = await self._fetch_files(batch, stop)
                if isinstance(fetched, FileFailure):
                    await self._send_failure(batch, "file failure", fetched)
                    return False
                if stop.is_set():  # a report during the download said stop
                    return True
                files = fetched
            return await self._build_bench_and_play(playing, files)

    async def _build_bench_and_play(self, playing: _BatchInPlay, files: Mapping[str, Path]) -> bool:
        """`_build_and_play` once the Batch's files are in the cache, at `files` by
        SHA-256."""
        batch, stop = playing.batch, playing.stop
        fastchess = await self._shared.fastchess()
        compilers: dict[Side, UsedCompiler] = {}
        engines = await self._build_both(batch, compilers, files)
        if engines is None:
            return False
        dev, base = engines
        if stop.is_set():
            return True
        cpus = self._cpus.cpu_list
        if batch.concurrency > self._cpus.threads:
            logger.warning(
                "Batch %d: %d game slots on %d CPUs; slots will share CPUs",
                batch.id,
                batch.concurrency,
                self._cpus.threads,
            )
        report = (await bench_engines(dev, base, batch.concurrency, cpus)).model_copy(
            update=_compiled(compilers)
        )
        try:
            reply = await self._shared.instance.bench(batch.id, report)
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

        # fastchess autosaves its tournament state where it runs: here, not wherever the
        # worker was started.
        games_dir = _games_root(self._shared.home) / str(batch.id)

        async def run(part: Part, pairs: PairTally) -> None:
            """Play the part's pairs into `pairs`."""
            pgn_runs = playing.pgn_runs
            pgnout = self._pgnout(batch, len(pgn_runs)) if batch.save_pgns else None
            if pgnout is not None:
                pgn_runs.append((pairs, pgnout))
            command = fastchess_command(
                fastchess,
                batch,
                (dev, base),
                reply.tc,
                self._machine.syzygy,
                book=None if batch.book is None else files[batch.book.sha256],
                affinity=cpus,
                part=part,
                pgnout=pgnout,
            )
            timing = await play(
                command,
                part.pair_count,
                pairs,
                stop,
                cpus=cpus,
                cwd=games_dir,
                clock=self._shared.run_clock,
            )
            _log_idle(batch, part, timing)

        _clear_fastchess_dirs(games_dir)
        games_dir.mkdir(parents=True, exist_ok=True)
        try:
            await playing.play_parts(run)
        finally:
            _clear_fastchess_dirs(games_dir)
            # The last Lane to finish leaves no `games` behind.
            with contextlib.suppress(OSError):
                games_dir.parent.rmdir()
        return True

    async def _build_both(
        self,
        batch: Batch,
        compilers: dict[Side, UsedCompiler],
        files: Mapping[str, Path],
    ) -> tuple[Path, Path] | None:
        """Dev's and Base's engines, each with its Network from `files`, or None if either
        failed to build. `compilers` gets the compiler each side was built, or tried to
        be built, with."""
        dev = await self._build(batch, "dev", compilers, files)
        if dev is None:
            return None
        base = await self._build(batch, "base", compilers, files)
        return None if base is None else (dev, base)

    async def _build(
        self,
        batch: Batch,
        side: Side,
        compilers: dict[Side, UsedCompiler],
        files: Mapping[str, Path],
    ) -> Path | None:
        """Build one side's engine with the first compiler its Build profile accepts that
        this worker has. When the build fails, tell the instance, which Blocks this worker
        from the test, and return None: the build is never retried here."""
        spec = batch.dev if side == "dev" else batch.base
        machine = self._machine
        compiler = choose_compiler(spec.compilers, machine.capabilities, spec.cpu_flags)
        try:
            if compiler is None:
                raise BuildError(_no_compiler(spec, machine), "")
            compilers[side] = compiler
            tool = machine.toolchain.tools[compiler.compiler]
            return await self._shared.builds.build(spec, str(compiler), tool.make_vars, files)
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
                paths = await self._shared.files.fetch(batch.files, self._shared.instance)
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
        if await deliver(batch.id, what, lambda: self._shared.instance.failure(batch.id, failure)):
            logger.warning("Batch %d: not played; Blocked from test %d", batch.id, batch.test_id)

    @staticmethod
    def _drop(batch: Batch, problem: InstanceProblem) -> None:
        """Drop the Batch if the instance says it is no longer this worker's; otherwise
        raise the problem."""
        if problem.type not in BATCH_GONE:
            raise problem
        logger.warning("Batch %d: dropped, %s", batch.id, problem.detail)

    async def _report(self, playing: _BatchInPlay) -> ReportReply | None:
        """Send the cumulative report, retrying for as long as the instance can't take it,
        and once it is accepted tell `playing` which pairs it finished and the reply.

        Returns None when the Batch is no longer this worker's, such as after its lease
        ran out: its unfinished pairs are someone else's now.
        """
        batch = playing.batch
        report = playing.tally.report()
        finished = set(playing.tally.finished)
        reply = await deliver(
            batch.id, "report", lambda: self._shared.instance.report(batch.id, report)
        )
        if reply is not None:
            playing.accepted(finished, reply)
            if reply.disabled is not None:
                _log_disabled(reply.disabled)
        return reply


class Worker:
    def __init__(  # noqa: PLR0913  # all keyword-only, the last three with defaults
        self,
        config: WorkerConfig,
        *,
        http: httpx2.AsyncClient,
        home: Path,
        probe: Callable[[], Awaitable[Machine]],
        fastchess: Path | None = None,
        file_cache_bytes: int = DEFAULT_FILE_CACHE_BYTES,
        relaunch: Relaunch = relaunch,
        run_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`probe` finds what the machine can do. `fastchess` is a binary to use in place
        of the pinned release. The file cache holds at most `file_cache_bytes`. With
        auto-update on in `config`, the worker uses `relaunch` to become the
        instance's version whenever that differs from its own, once no Lane plays. It
        times each fastchess run by `run_clock`, in seconds."""
        self._config = config
        self._instance = InstanceClient(http, config)
        # Absolute, since fastchess runs in a directory of its own and is given paths
        # under it.
        self._home = home.absolute()
        self._probe = probe
        self._machine: Machine | None = None
        self._probed_at = 0.0
        # The machine as probed with new Capabilities, until the worker says hello with them.
        self._changed_machine: Machine | None = None
        # How often to probe the machine again, before the next lease.
        self.reprobe_seconds = REPROBE_SECONDS
        pgn_dir = self._home / "pgns"
        self._uploader = PgnUploader(self._instance, pgn_dir / "pending", config.url)
        self._shared = Shared(
            instance=self._instance,
            http=http,
            home=self._home,
            files=FileCache(file_cache_dir(self._home), file_cache_bytes),
            fastchess=None if fastchess is None else fastchess.absolute(),
            pgn_dir=pgn_dir,
            keep_pgn=self._uploader.keep,
            run_clock=run_clock,
        )
        # How long to wait before asking again for work when the instance says none.
        self._retry_after = _RETRY_SECONDS
        self._relaunch = relaunch
        # The instance's version that the worker last said it stays behind, with
        # auto-update off, so it says so once per version.
        self._said_behind: str | None = None
        # When, by `time.monotonic()`, the worker may next try to relaunch: later than
        # now for a while after a relaunch failed.
        self._next_update = 0.0
        # How long to wait before asking again when refused for the protocol version.
        self.upgrade_retry_seconds = UPGRADE_RETRY_SECONDS

    @property
    def report_interval(self) -> float:
        """Seconds between progress reports while a Batch plays."""
        return self._shared.report_interval

    @report_interval.setter
    def report_interval(self, seconds: float) -> None:
        self._shared.report_interval = seconds

    @contextlib.asynccontextmanager
    async def uploading(self) -> AsyncGenerator[None]:
        """Drain pending PGNs in the background. Cancellation leaves them on disk."""
        async with self._uploader.running():
            if self._machine is not None:
                self._uploader.wake()
            yield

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
        self._changed_machine = None
        self._uploader.wake()
        self._retry_after = welcome.retry_after
        # A hello is a restart, with no Lane playing: any directory fastchess played
        # in was left by a worker killed mid-Batch.
        _clear_fastchess_dirs(_games_root(self._home))
        logger.info("Said hello: %s", _listed(machine.capabilities.tools))
        return welcome

    async def _capabilities_changed(self) -> bool:
        """Whether the machine has other Capabilities than the worker said hello with,
        probing it again when that is due. Lanes may play meanwhile."""
        due = time.monotonic() - self._probed_at >= self.reprobe_seconds
        if due and self._machine is not None and self._changed_machine is None:
            machine = await self._probe_machine()
            if machine.capabilities == self._machine.capabilities:
                self._machine = machine
            else:
                logger.info("The machine's Capabilities changed; saying hello again when free")
                self._changed_machine = machine
        return self._changed_machine is not None

    async def _current_machine(self) -> Machine:
        """The machine as last probed, probing again when that is due and saying hello
        again if its Capabilities changed. Only while no Lane plays: a hello is a restart,
        which clears the worker's Blocks and the directories fastchess plays in."""
        if self._machine is None:
            await self.hello()
        elif await self._capabilities_changed():
            await self.hello(self._changed_machine)
        if self._machine is None:  # hello sets it
            raise RuntimeError("no Capabilities after hello")
        return self._machine

    def _update_due(self) -> str | None:
        """The instance's version, if the worker should relaunch as it now."""
        version = self._instance.server_version
        if version == WORKER_VERSION or not self._config.auto_update:
            return None
        return version if time.monotonic() >= self._next_update else None

    def _update_if_due(self) -> None:
        """Relaunch as the instance's version if it differs from this worker's, unless
        auto-update is off, which it says once. A relaunch that fails leaves the worker
        as it is, to try again in an hour."""
        latest = self._instance.server_version
        if not self._config.auto_update and latest not in {None, WORKER_VERSION, self._said_behind}:
            self._said_behind = latest
            logger.warning(
                "The instance is on version %s and this worker on %s; auto-update is off",
                latest,
                WORKER_VERSION,
            )
        version = self._update_due()
        if version is None:
            return
        logger.info("The instance is on version %s; relaunching as that version", version)
        try:
            self._relaunch(version)
        except RelaunchError as error:
            self._next_update = time.monotonic() + UPDATE_RETRY_SECONDS
            logger.error(
                "Can't update the worker to version %s: %s; trying again in %.0f min",
                version,
                error,
                UPDATE_RETRY_SECONDS / 60,
            )

    async def _request_batch(self, free: CpuSet, playing: list[int]) -> BatchOffer:
        offer = await self._instance.request_batch(free, playing)
        if offer.disabled is not None:
            _log_disabled(offer.disabled, offer.retry_after)
        return offer

    async def work_once(self) -> float | None:
        """Play Batches until every Lane is free: one on a Lane that takes every CPU, and
        on an SPSA test as many as its Lanes go on being leased. With no work, returns how
        long to wait before asking again.

        First, while no Lane plays, the worker says hello again if its Capabilities
        changed, and relaunches as the instance's version when that differs from its own
        and auto-update is on. Once either is due, its Lanes lease no more, so that they
        are all free at once. Probing the machine again only holds up the next lease, not
        the Lanes that play."""
        machine = await self._current_machine()
        self._update_if_due()

        async def play(batch: Batch | DatagenBatch) -> None:
            if isinstance(batch, DatagenBatch):
                # Its Chunks go back to the run when the lease ends (#265 plays them).
                logger.warning("Batch %d: this worker can't play Datagen runs yet", batch.id)
                await anyio.sleep(self._retry_after)
                return
            # As last probed, which may be since the first Lane was leased.
            await Lane(self._shared, self._machine or machine, batch.lane).play(batch)

        async def step_due() -> bool:
            return self._update_due() is not None or await self._capabilities_changed()

        lanes = Lanes(
            machine.capabilities.all_cpus,
            request=self._request_batch,
            play=play,
            step_due=step_due,
            rest_seconds=self._retry_after,
        )
        return await lanes.work()

    async def run(self) -> None:
        """Work until the instance refuses the worker's token, or it relaunches as the
        instance's version."""
        async with self.uploading():
            await self._work_forever()

    def _needs_upgrade(self, problem: InstanceProblem) -> float:
        """Relaunch as the instance's version, refused for this one's protocol version;
        failing that, return how long to wait before asking again."""
        self._update_if_due()
        wait = self.upgrade_retry_seconds
        logger.warning(
            "This worker needs an upgrade (%s); asking again in %.0f min",
            problem.detail,
            wait / 60,
        )
        return wait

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
                if problem.type == ProblemType.UPGRADE_REQUIRED:
                    wait = self._needs_upgrade(problem)
                    greeted = False  # once upgraded, it says hello afresh
                else:
                    logger.warning("The instance refused a call: %s", problem)
                    greeted = problem.type != ProblemType.HELLO_REQUIRED
                    wait = self._retry_after
            except httpx2.TransportError as error:
                logger.warning("Can't reach the instance (%s); retrying in %.0fs", error, backoff)
                wait, backoff = backoff, min(backoff * 2, MAX_BACKOFF_SECONDS)
            except GamesError as error:
                logger.error("%s\n%s", error, error.log)  # the log is the detail
                wait = self._retry_after
            if wait:
                await anyio.sleep(wait)
