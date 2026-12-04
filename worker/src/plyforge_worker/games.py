"""Playing a Batch's games through fastchess and counting them into pentanomial pairs."""

import json
import logging
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

from plyforge_protocol import BookVariant, Report, Termination, format_pair_ranges
from plyforge_worker.cpus import format_cpu_list
from plyforge_worker.pinning import keep_children_out_of_ecoqos, open_process

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from plyforge_protocol import Batch

logger = logging.getLogger(__name__)

DEV, BASE = "dev", "base"
EVENT_PREFIX = b'{"event":'
_MAX_LINE = 1 << 20
_TAIL_LINES = 50
# Dev's points for a result, keyed by (result, Dev's colour).
_DEV_POINTS = {
    ("1-0", "white"): 1.0,
    ("1-0", "black"): 0.0,
    ("0-1", "white"): 0.0,
    ("0-1", "black"): 1.0,
    ("1/2-1/2", "white"): 0.5,
    ("1/2-1/2", "black"): 0.5,
}


class GamesError(Exception):
    """fastchess failed. `log` is the end of its output."""

    def __init__(self, message: str, log: str) -> None:
        super().__init__(message)
        self.log = log


@dataclass
class PairTally:
    """Builds pentanomial pairs from fastchess `-events`, from Dev's point of view.

    A pair is the two games of one fastchess round: the same opening with colours
    swapped. Round r is pair `pair_start + r - 1`. Nothing about a pair counts, its
    games included, until both games have finished: a pair left half-played goes
    back to the test and is played again in full.
    """

    pair_start: int
    pentanomial: list[int] = field(default_factory=lambda: [0] * 5)
    wins: int = 0
    losses: int = 0
    draws: int = 0
    endings: Counter[Termination] = field(default_factory=Counter)
    finished: set[int] = field(default_factory=set)
    _games: dict[int, tuple[int, str]] = field(default_factory=dict)
    # The finished games of each round still missing its other game: points and ending.
    _played: dict[int, list[tuple[float, object]]] = field(default_factory=dict)

    def feed(self, event: dict[str, object]) -> None:
        """Take one fastchess event."""
        match event:
            case {
                "event": "game_started",
                "game": int(game),
                "round": int(round_),
                "white": str(white),
            }:
                self._games[game] = (round_, "white" if white == DEV else "black")
            case {"event": "game_finished", "game": int(game), "result": str(result)}:
                self._finish(game, result, event.get("termination"))

    def _finish(self, game: int, result: str, termination: object) -> None:
        if game not in self._games:
            return
        round_, colour = self._games.pop(game)
        points = _DEV_POINTS.get((result, colour))
        if points is None:  # "*": the game has no result
            return
        pair = self._played.setdefault(round_, [])
        pair.append((points, termination))
        if len(pair) < 2:  # noqa: PLR2004  # two games make a pair
            return
        del self._played[round_]
        for game_points, ending in pair:
            self._count_game(game_points, ending)
        self.pentanomial[int(sum(game_points for game_points, _ in pair) * 2)] += 1
        self.finished.add(self.pair_start + round_ - 1)

    def _count_game(self, points: float, termination: object) -> None:
        if points == 1.0:
            self.wins += 1
        elif points == 0.0:
            self.losses += 1
        else:
            self.draws += 1
        try:
            self.endings[Termination(str(termination))] += 1
        except ValueError:
            logger.warning("Unknown fastchess termination %r", termination)

    def report(self) -> Report:
        return Report(
            finished=format_pair_ranges(self.finished),
            pentanomial=list(self.pentanomial),
            wins=self.wins,
            losses=self.losses,
            draws=self.draws,
            endings=dict(self.endings),
        )


def fastchess_command(  # noqa: PLR0913  # the Batch, its engines and the worker's setup
    fastchess: Path,
    batch: Batch,
    engines: tuple[Path, Path],
    tc: str,
    syzygy: str | None = None,
    *,
    book: Path | None = None,
    affinity: Sequence[int] | None = None,
) -> list[str]:
    """fastchess's arguments for a Batch between Dev's and Base's `engines`, played at
    `tc`: the test's time control scaled to this worker's speed.

    A Batch with a Book plays from `book`, the worker's verified copy of it: fastchess
    shuffles it with the Batch's opening seed and starts at its first pair, so pair n
    plays position n of the shuffle, wrapping round, whichever Batch plays it. Without
    a Book, games start from the initial position.

    Each engine gets its side's `Threads` when that is more than the UCI default of one.
    A test that needs Syzygy tables adjudicates with the worker's, at `syzygy`.

    With an `affinity` CPU list, single-threaded games pin each game slot to one of its
    CPUs, both engines sharing it. fastchess pins nothing when an engine has more
    threads, and can't when there are more slots than CPUs, so then the list is left
    out."""
    dev_options = [f"option.Threads={batch.dev_threads}"] if batch.dev_threads > 1 else []
    base_options = [f"option.Threads={batch.base_threads}"] if batch.base_threads > 1 else []
    if batch.dev_hash is not None:
        dev_options.append(f"option.Hash={batch.dev_hash}")
    if batch.base_hash is not None:
        base_options.append(f"option.Hash={batch.base_hash}")
    dev, base = engines
    tablebases = []
    if batch.syzygy is not None and syzygy is not None:
        tablebases = ["-tb", syzygy, "-tbpieces", str(batch.syzygy)]
    pinned = []
    single_threaded = batch.dev_threads == batch.base_threads == 1
    if affinity and single_threaded and batch.concurrency <= len(affinity):
        pinned = ["-use-affinity", format_cpu_list(affinity)]
    openings = []
    if batch.book is not None:
        if book is None:
            raise ValueError("a Batch with a Book needs the Book's local copy")
        plies = [] if batch.book.plies is None else [f"plies={batch.book.plies}"]
        variant = "fischerandom" if batch.book.variant == BookVariant.FRC else "standard"
        book_options = [
            f"file={book}",
            f"format={batch.book.format}",
            "order=random",
            *plies,
            f"start={batch.pair_start + 1}",  # fastchess counts from one
        ]
        openings = [
            "-variant", variant,
            "-openings", *book_options,
            "-srand", str(batch.opening_seed),
        ]  # fmt: skip  # one flag and its values per line, as fastchess documents them
    return [
        str(fastchess),
        "-events", "file=-",
        "-concurrency", str(batch.concurrency),
        "-rounds", str(batch.pair_count),
        "-games", "2",
        "-repeat",
        "-recover",
        *openings,
        *tablebases,
        *pinned,
        "-engine", f"cmd={dev}", f"name={DEV}", f"tc={tc}", *dev_options,
        "-engine", f"cmd={base}", f"name={BASE}", f"tc={tc}", *base_options,
    ]  # fmt: skip  # one flag and its values per line, as fastchess documents them


async def play(
    command: list[str],
    batch: Batch,
    tally: PairTally,
    stop: anyio.Event,
    *,
    cpus: Sequence[int] | None = None,
) -> None:
    """Play the Batch with a `fastchess_command`, feeding `tally` as games finish.
    fastchess, and so every engine it starts, runs inside a hard mask over `cpus`, if
    given.

    Setting `stop` ends fastchess.
    """
    tail: deque[str] = deque(maxlen=_TAIL_LINES)
    async with await open_process(command, cpus=cpus) as process:
        if process.stdout is None:
            raise GamesError("fastchess has no stdout", "")
        lines = BufferedByteReceiveStream(process.stdout)

        async def terminate_on_stop() -> None:
            await stop.wait()
            process.terminate()

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(terminate_on_stop)
            tasks.start_soon(keep_children_out_of_ecoqos, process)
            while True:
                try:
                    line = await lines.receive_until(b"\n", _MAX_LINE)
                except anyio.IncompleteRead, anyio.EndOfStream:
                    break
                if line.startswith(EVENT_PREFIX):
                    tally.feed(json.loads(line))
                else:
                    tail.append(line.decode(errors="replace"))
            tasks.cancel_scope.cancel()
        returncode = await process.wait()
    if returncode != 0 and not stop.is_set() and len(tally.finished) < batch.pair_count:
        raise GamesError(f"fastchess exited with {returncode}", "\n".join(tail))
