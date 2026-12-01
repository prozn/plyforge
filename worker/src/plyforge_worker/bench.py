"""Benching engines at full load: `<binary> bench` on every game slot at once.

The node count checks the build against the commit's bench, and the speed scales
the test's time control. Both come from the same run, after a warm-up run that brings
the CPU to the clock speed it holds under load.
"""

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING

import anyio

from plyforge_protocol import MAX_BENCH, BenchFailure, BenchReport, BenchResult
from plyforge_worker.pinning import run_process

if TYPE_CHECKING:
    from collections.abc import Sequence

    from plyforge_protocol import Side

logger = logging.getLogger(__name__)

# Benches at full load take longer than alone; OpenBench allows 60 s.
BENCH_TIMEOUT_SECONDS = 120.0
_LOG_TAIL_CHARS = 4096
# On a line upper-cased with every run of other characters made one space. Covers the
# Stockfish (`Nodes searched : N`, `Nodes/second : N`) and Ethereal (`N nodes N nps`)
# formats, as OpenBench's parser does.
_NODES = re.compile(r"\b(\d+) NODES\b|\bNODES(?: SEARCHED)? (\d+)\b")
_NPS = re.compile(r"\b(\d+) NPS\b|\bNPS (\d+)\b|\bNODES SECOND (\d+)\b")


class BenchError(Exception):
    """An engine's bench failed or printed no node count and speed. `log` is its output."""

    def __init__(self, message: str, log: str) -> None:
        super().__init__(message)
        self.log = log


def _first_number(match: re.Match[str]) -> int:
    return int(next(group for group in match.groups() if group is not None))


def parse_bench(output: str) -> tuple[int, int]:
    """The node count and nodes per second a bench printed, from its last lines that
    give them."""
    nodes = nps = None
    for line in reversed(output.splitlines()):
        clean = " ".join(re.sub(r"[^A-Za-z0-9]+", " ", line).upper().split())
        if nodes is None and (match := _NODES.search(clean)):
            nodes = _first_number(match)
        if nps is None and (match := _NPS.search(clean)):
            nps = _first_number(match)
        if nodes is not None and nps is not None:
            return _checked(nodes, nps, output)
    raise BenchError("the bench printed no node count and speed", output[-_LOG_TAIL_CHARS:])


def _checked(nodes: int, nps: int, output: str) -> tuple[int, int]:
    """The totals, once the protocol can carry them: a speed, and a node count that fits."""
    if nps <= 0:
        raise BenchError("the bench reported a speed of 0 nps", output[-_LOG_TAIL_CHARS:])
    if nodes > MAX_BENCH:
        raise BenchError(f"the bench's node count {nodes} is too large", output[-_LOG_TAIL_CHARS:])
    return nodes, nps


async def _bench_once(binary: Path, cpu: int | None) -> tuple[int, int]:
    # The bench runs in the binary's own directory, where a path relative to the
    # worker's, such as one under a `.dev/worker` home, no longer leads to it.
    binary = Path(await anyio.Path(binary).absolute())
    try:
        with anyio.fail_after(BENCH_TIMEOUT_SECONDS):
            returncode, output = await run_process(
                [str(binary), "bench"], cpus=None if cpu is None else (cpu,), cwd=binary.parent
            )
    except TimeoutError as error:
        raise BenchError(f"{binary.name} bench timed out", "") from error
    except OSError as error:  # the binary wouldn't start
        raise BenchError(f"{binary.name} bench could not start: {error}", "") from error
    if returncode != 0:
        raise BenchError(f"{binary.name} bench exited with {returncode}", output[-_LOG_TAIL_CHARS:])
    return parse_bench(output)


async def bench_every_slot(
    binary: Path, slots: int, cpus: Sequence[int] | None = None
) -> BenchResult:
    """`binary bench` on `slots` processes at once, each slot's result in order. With a
    CPU list, slot i's copy runs on `cpus[i]`, the CPU fastchess gives that slot; slots
    beyond the list share its CPUs in turn, as their games would."""
    results: list[tuple[int, int]] = [(0, 0)] * slots

    async def run(slot: int) -> None:
        cpu = None if not cpus else cpus[slot % len(cpus)]
        results[slot] = await _bench_once(binary, cpu)

    try:
        async with anyio.create_task_group() as tasks:
            for slot in range(slots):
                tasks.start_soon(run, slot)
    except* BenchError as failed:
        raise failed.exceptions[0] from None  # the first slot to fail says why
    return BenchResult(nodes=[n for n, _ in results], nps=[float(s) for _, s in results])


async def bench_engines(
    dev: Path, base: Path, slots: int, cpus: Sequence[int] | None = None
) -> BenchReport | BenchFailure:
    """Both engines' benches on every slot, after a warm-up run of Base's, or which of
    them failed and how; each slot on its CPU in `cpus`, if given. The failure's output
    goes to the log."""
    side: Side = "base"
    try:
        await bench_every_slot(base, slots, cpus)
        base_result = await bench_every_slot(base, slots, cpus)
        side = "dev"
        dev_result = await bench_every_slot(dev, slots, cpus)
    except BenchError as error:
        logger.error("%s bench failed: %s\n%s", side, error, error.log)  # the log is the detail
        return BenchFailure(failed=side, error=str(error)[:500])
    return BenchReport(dev=dev_result, base=base_result)
