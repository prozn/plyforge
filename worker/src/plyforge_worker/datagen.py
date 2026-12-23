"""Playing a Datagen run's Batches: the Engine's own datagen, one process per thread.

Each process plays one Chunk into a file, which is uploaded as soon as it is finished. A
Chunk that isn't uploaded, for whatever reason, is dropped: its lease ends, and it is played
again from the same seed (ADR 0007).
"""

import contextlib
import logging
from collections import deque
from typing import TYPE_CHECKING

import anyio

from plyforge_protocol import (
    DatagenBench,
    DatagenFailure,
    DatagenReport,
    FileFailure,
    choose_compiler,
    chunk_command,
    log_tail,
)
from plyforge_worker.batch_dirs import batch_dir
from plyforge_worker.bench import BenchError, bench_every_slot
from plyforge_worker.builds import BuildError
from plyforge_worker.delivery import Undelivered, deliver, log_disabled
from plyforge_worker.pinning import run_process

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from pathlib import Path

    from plyforge_protocol import CpuSet, DatagenBatch, DatagenStage, LeasedChunk, ReportReply
    from plyforge_worker.capabilities import Machine
    from plyforge_worker.worker import Shared

logger = logging.getLogger(__name__)

# How long a finished Chunk's upload is tried again before it is dropped: enough for an
# instance to restart. A try that began within it may take the HTTP client's timeout more.
UPLOAD_SECONDS = 60.0


class _EngineError(Exception):
    """The run's engine failed, as `failure` tells the instance."""

    def __init__(self, failure: DatagenFailure | FileFailure) -> None:
        super().__init__(failure.error)
        self.failure = failure


class _Stop:
    """Whether to stop playing a Batch, which kills what runs in a `stoppable` block, or
    only to start no more Chunks."""

    def __init__(self) -> None:
        self.event = anyio.Event()
        self._chunks_begun = False
        self._last_chunks = False
        self._scopes: set[anyio.CancelScope] = set()

    def set(self) -> None:
        self.event.set()
        for scope in self._scopes:
            scope.cancel()

    def is_set(self) -> bool:
        return self.event.is_set()

    def begin_chunks(self) -> None:
        """The engine is ready, and its Chunks are played from now on."""
        self._chunks_begun = True

    def after_these_chunks(self) -> None:
        """Start no more Chunks but finish those being played; with none, stop now."""
        self._last_chunks = True
        if not self._chunks_begun:
            self.set()

    def may_start_chunk(self) -> bool:
        return not self._last_chunks and not self.is_set()

    @contextlib.contextmanager
    def stoppable(self) -> Generator[None]:
        """Cancel the block when play is to stop: at once if it is already."""
        with anyio.CancelScope() as scope:
            if self.is_set():
                scope.cancel()
            self._scopes.add(scope)
            try:
                yield
            finally:
                self._scopes.discard(scope)


class DatagenLane:
    """The CPUs a datagen Batch is leased to, one thread per Chunk being played: it builds
    and benches the run's engine, then plays and uploads the Batch's Chunks. It takes what a
    `Lane` does."""

    def __init__(self, shared: Shared, machine: Machine, cpus: CpuSet) -> None:
        self._shared = shared
        self._machine = machine
        self._cpus = cpus

    async def play(self, batch: DatagenBatch) -> None:
        """Play the Batch until its Chunks are all played or the instance says stop, and
        report an engine that fails, which Blocks the worker from the run."""
        logger.info(
            "Batch %d: Datagen run %d, %d Chunks of %d games",
            batch.id,
            batch.run_id,
            len(batch.chunks),
            batch.games_per_chunk,
        )
        stop = _Stop()
        played = anyio.Event()
        # What went wrong first; raised or reported once nothing is being played.
        errors: list[Exception] = []

        async def renew_lease() -> None:
            while True:
                with anyio.move_on_after(self._shared.report_interval):
                    await played.wait()
                if played.is_set():
                    return
                try:
                    await self._renew(batch, stop)
                except Exception as error:  # raised below, outside the task group
                    errors.append(error)
                    stop.set()
                if stop.is_set():
                    return

        # As for a test's Batch, a report in flight is never cancelled.
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(renew_lease)
            try:
                await self._build_and_play(batch, stop, errors)
            except Exception as error:  # as above
                errors.append(error)
            played.set()
        if not errors:
            logger.info("Batch %d: %s", batch.id, "stopped" if stop.is_set() else "done")
            return
        if not isinstance(errors[0], _EngineError):
            raise errors[0]
        failure = errors[0].failure
        # Sent until the instance takes it, as a test's is: it could otherwise lease this
        # worker the same run again.
        if await deliver(
            batch.id, "failure", lambda: self._shared.instance.failure(batch.id, failure)
        ):
            logger.warning(
                "Batch %d: given up; Blocked from Datagen run %d", batch.id, batch.run_id
            )

    async def _renew(self, batch: DatagenBatch, stop: _Stop) -> None:
        self._follow(
            stop,
            await deliver(
                batch.id,
                "report",
                lambda: self._shared.instance.report(batch.id, DatagenReport()),
            ),
        )

    @staticmethod
    def _follow(stop: _Stop, reply: ReportReply | None) -> None:
        """Do as the instance's reply says; with none, as the lease is lost, stop."""
        if reply is not None and reply.disabled is not None:
            log_disabled(reply.disabled)
        if reply is None or reply.action == "stop":
            stop.set()
        elif reply.action == "finish":
            stop.after_these_chunks()

    async def _build_and_play(
        self, batch: DatagenBatch, stop: _Stop, errors: list[Exception]
    ) -> None:
        """Fetch the run's Network, build and bench its engine, and play the Chunks once the
        instance accepts the bench. A thread's failure goes to `errors`; any before the
        Chunks is raised."""
        with self._shared.files.in_use(batch.files):
            files = await self._shared.fetch_files(batch, stop.event) if batch.files else {}
            if isinstance(files, FileFailure):
                raise _EngineError(files)
            if stop.is_set():  # which cut the fetch short, so `files` may lack the Network
                return
            engine = bench = None
            with stop.stoppable():
                engine = await self._build(batch, files)
                bench = await self._bench(batch, engine)
            if engine is None or bench is None or stop.is_set():
                return
            await self._send_bench(batch, bench, stop)
            if not stop.is_set():
                await self._play_chunks(batch, engine, stop, errors)

    async def _build(self, batch: DatagenBatch, files: Mapping[str, Path]) -> Path:
        spec, machine = batch.build, self._machine
        compiler = choose_compiler(spec.compilers, machine.capabilities, spec.cpu_flags)
        try:
            return await self._shared.build(spec, machine, compiler, files)
        except BuildError as error:
            raise _failed("build", batch, str(error), error.log) from error

    async def _bench(self, batch: DatagenBatch, engine: Path) -> DatagenBench:
        """The engine's bench on every thread. Only its node count matters, so it needs no
        warm-up run."""
        try:
            result = await bench_every_slot(engine, self._cpus.threads, self._cpus.cpu_list)
        except BenchError as error:
            raise _failed("bench", batch, str(error), error.log) from error
        return DatagenBench(bench=result)

    async def _send_bench(self, batch: DatagenBatch, bench: DatagenBench, stop: _Stop) -> None:
        """Have the instance check the bench, before any Chunk is played."""
        reply = await deliver(
            batch.id, "bench", lambda: self._shared.instance.datagen_bench(batch.id, bench)
        )
        self._follow(stop, reply)
        if stop.is_set():
            logger.warning("Batch %d: not played; the instance said stop", batch.id)

    async def _play_chunks(
        self, batch: DatagenBatch, engine: Path, stop: _Stop, errors: list[Exception]
    ) -> None:
        """Play the Batch's Chunks, each thread taking the next as it finishes one, until
        none is left, no more are to start or a thread fails, which stops the others."""
        waiting = deque(batch.chunks)
        stop.begin_chunks()

        async def work(thread: int, directory: Path) -> None:
            cpus = self._cpus.cpu_list
            pinned = None if cpus is None else (cpus[thread],)
            try:
                while waiting and stop.may_start_chunk():
                    chunk = waiting.popleft()
                    out = directory / f"{chunk.index}.vf"
                    content = await self._play_chunk(
                        batch, chunk, engine=engine, out=out, cpus=pinned, stop=stop
                    )
                    if content is not None:
                        await self._upload(batch, chunk, content, stop)
            except Exception as error:  # raised or reported by `play`
                errors.append(error)
                stop.set()

        with batch_dir(self._shared.home, batch.id) as directory:
            async with anyio.create_task_group() as threads:
                for thread in range(self._cpus.threads):
                    threads.start_soon(work, thread, directory)

    async def _play_chunk(  # noqa: PLR0913  # the Chunk, and where and how it is played
        self,
        batch: DatagenBatch,
        chunk: LeasedChunk,
        *,
        engine: Path,
        out: Path,
        cpus: tuple[int, ...] | None,
        stop: _Stop,
    ) -> bytes | None:
        """The Chunk's viriformat, written to `out` and removed from there; None if play is
        to stop, which kills the engine."""
        command = chunk_command(
            batch.command,
            batch.extra_args,
            exe=engine,
            games=batch.games_per_chunk,
            out=out,
            seed=chunk.seed,
        )
        result = None
        with stop.stoppable():
            try:
                result = await run_process(command, cpus=cpus, cwd=out.parent)
            except OSError as error:
                problem = f"the datagen could not start: {error}"
                raise _failed("datagen", batch, problem, "") from error
        if result is None:
            return None
        returncode, output = result
        if returncode != 0:
            problem = f"the datagen of Chunk {chunk.index} exited with {returncode}"
            raise _failed("datagen", batch, problem, output)
        path = anyio.Path(out)
        try:
            content = await path.read_bytes()
        except OSError as error:
            why = "wrote no file" if isinstance(error, FileNotFoundError) else f"its file: {error}"
            problem = f"the datagen of Chunk {chunk.index} exited with 0 but {why}"
            raise _failed("datagen", batch, problem, output) from error
        with contextlib.suppress(OSError):  # it goes with the Batch's directory
            await path.unlink()
        return content

    async def _upload(
        self, batch: DatagenBatch, chunk: LeasedChunk, content: bytes, stop: _Stop
    ) -> None:
        """Upload a finished Chunk, even when play is to stop meanwhile: the instance may
        still take it. One it can't be given for a while is dropped."""
        what = f"upload of Chunk {chunk.index}"
        try:
            reply = await deliver(
                batch.id,
                what,
                lambda: self._shared.instance.upload_chunk(batch.id, chunk.index, content),
                give_up_after=UPLOAD_SECONDS,
            )
        except Undelivered as error:
            logger.warning("Batch %d: dropped Chunk %d: %s", batch.id, chunk.index, error)
            return
        self._follow(stop, reply)


def _failed(stage: DatagenStage, batch: DatagenBatch, problem: str, output: str) -> _EngineError:
    """The engine's failure at `stage`, logged with the end of its output."""
    log = log_tail(output.encode())
    logger.error("Batch %d: %s failed: %s\n%s", batch.id, stage, problem, log)
    return _EngineError(DatagenFailure(failed=stage, error=problem[:500], log=log))
