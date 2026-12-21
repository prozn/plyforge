"""Playing a Batch's games through fastchess and counting them into pentanomial pairs."""

import json
import logging
import os
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple, Protocol

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

from plyforge_protocol import (
    BookVariant,
    PairResults,
    PerturbationResult,
    Report,
    Termination,
    format_pair_ranges,
)
from plyforge_protocol.time_control import Clock, Depth, Movetime, Nodes, parse_time_control
from plyforge_protocol.uci_options import parse_options
from plyforge_worker.cpus import format_cpu_list
from plyforge_worker.pinning import keep_children_out_of_ecoqos, open_process

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from pathlib import Path

    from plyforge_protocol import Batch, OptionValue, Perturbation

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


class _FinishedGame(NamedTuple):
    """One finished game of a pair still missing its other game."""

    points: float  # Dev's
    termination: object  # as fastchess gave it
    pgn_id: int  # its `GameId` in fastchess's PGN


def _pair_results(first: float, second: float) -> PairResults:
    """One pair's results from Dev's points in its two games."""
    points = (first, second)
    pentanomial = [0] * 5
    pentanomial[int(sum(points) * 2)] = 1
    wins, losses = points.count(1.0), points.count(0.0)
    return PairResults(
        pentanomial=pentanomial, wins=wins, losses=losses, draws=len(points) - wins - losses
    )


@dataclass
class PairTally:
    """Builds pentanomial pairs from fastchess `-events`, from Dev's point of view.

    A pair is the two games of one fastchess round: the same opening with colours
    swapped. Round r is pair `pair_start + r - 1`. Nothing about a pair counts, its
    games included, until both games have finished: a pair left half-played goes
    back to the test and is played again in full.
    """

    pair_start: int
    results: PairResults = field(default_factory=PairResults.empty)
    endings: Counter[Termination] = field(default_factory=Counter)
    finished: set[int] = field(default_factory=set)
    # The `GameId`s fastchess gives each finished pair's games in its PGN.
    pgn_games: dict[int, tuple[int, ...]] = field(default_factory=dict)
    _games: dict[int, tuple[int, str]] = field(default_factory=dict)
    # The finished games of each round still missing its other game.
    _played: dict[int, list[_FinishedGame]] = field(default_factory=dict)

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
                pgn_id = event.get("pgn_game_id")
                pgn_game = pgn_id if isinstance(pgn_id, int) else game
                self._finish(game, result, event.get("termination"), pgn_game)

    def _finish(self, game: int, result: str, termination: object, pgn_game: int) -> None:
        if game not in self._games:
            return
        round_, colour = self._games.pop(game)
        points = _DEV_POINTS.get((result, colour))
        if points is None:  # "*": the game has no result
            return
        pair = self._played.setdefault(round_, [])
        pair.append(_FinishedGame(points, termination, pgn_game))
        if len(pair) < 2:  # noqa: PLR2004  # two games make a pair
            return
        del self._played[round_]
        first, second = pair
        self.results += _pair_results(first.points, second.points)
        for played in pair:
            self._count_ending(played.termination)
        number = self.pair_start + round_ - 1
        self.finished.add(number)
        self.pgn_games[number] = tuple(played.pgn_id for played in pair)

    def games_of(self, pairs: set[int]) -> set[int]:
        """The PGN `GameId`s of those of `pairs` this tally finished."""
        return {game for number in pairs & self.finished for game in self.pgn_games[number]}

    def _count_ending(self, termination: object) -> None:
        try:
            self.endings[Termination(str(termination))] += 1
        except ValueError:
            logger.warning("Unknown fastchess termination %r", termination)

    def absorb(self, other: PairTally) -> None:
        """Count `other`'s finished pairs too, which are disjoint from these."""
        self.results += other.results
        self.endings.update(other.endings)
        self.finished |= other.finished

    def report(self) -> Report:
        return Report(
            finished=format_pair_ranges(self.finished),
            endings=dict(self.endings),
            **self.results.model_dump(),
        )


class RunTime:
    """How a fastchess run spends its game slots' time, timed by `clock`, in seconds,
    as events arrive: fastchess's events carry no times. The clock is read now, as the
    run starts, at each game's start and finish, and at `end`.

    A game counts from its `game_started` to its `game_finished`. One still playing
    when the run ends, as when it is stopped, counts up to the end: its slot was busy
    until then.
    """

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._started = clock()
        self._playing: dict[int, float] = {}
        self.wall_seconds = 0.0
        self.game_seconds = 0.0

    def feed(self, event: dict[str, object]) -> None:
        """Take one fastchess event, as it arrives."""
        match event:
            case {"event": "game_started", "game": int(game)}:
                self._playing[game] = self._clock()
            case {"event": "game_finished", "game": int(game)} if game in self._playing:
                self.game_seconds += self._clock() - self._playing.pop(game)

    def end(self) -> None:
        """The run ends now."""
        now = self._clock()
        for started in self._playing.values():
            self.game_seconds += now - started
        self._playing.clear()
        self.wall_seconds = now - self._started

    def idle(self, slots: int) -> float | None:
        """The share of `slots` times the wall time not spent in games, or None for a
        run that took no time."""
        if self.wall_seconds <= 0 or slots < 1:
            return None
        return 1 - self.game_seconds / (slots * self.wall_seconds)


class Part(NamedTuple):
    """The pairs of a Batch one fastchess run plays: all of a plain Batch's, or one
    Perturbation's of an SPSA Batch, which the engines play with its values."""

    pair_start: int
    pair_count: int
    perturbation: Perturbation | None = None

    @classmethod
    def all_of(cls, batch: Batch) -> Part:
        """All the Batch's pairs, with no Perturbation."""
        return cls(batch.pair_start, batch.pair_count)

    @classmethod
    def of(cls, perturbation: Perturbation) -> Part:
        """The Perturbation's pairs, played with its values."""
        return cls(perturbation.pair_start, perturbation.pair_count, perturbation)

    @property
    def name(self) -> str:
        """`Perturbation 7`, or `the Batch`."""
        return "the Batch" if self.perturbation is None else f"Perturbation {self.perturbation.id}"


class BatchTally(Protocol):
    """A Batch's tally, plain or SPSA: the parts to play, each into its own pairs'
    tally, and the report of what counts so far."""

    @property
    def finished(self) -> set[int]: ...

    def parts(self) -> Iterator[tuple[Part, PairTally]]:
        """Each part to play, in order, with the tally fastchess feeds as it plays it."""
        ...

    def add(self, part: Part, pairs: PairTally) -> bool:
        """Count `part`, played into `pairs`, once fastchess is done with it. Returns
        False when it ended too soon to count, and play goes no further."""
        ...

    def report(self) -> Report: ...


def tally_for(batch: Batch) -> BatchTally:
    """A fresh tally for the Batch: per Perturbation for an SPSA Batch."""
    if batch.perturbations:
        return PerturbationTally(batch.perturbations)
    part = Part.all_of(batch)
    return PlainTally(part, PairTally(pair_start=part.pair_start))


@dataclass
class PlainTally:
    """A plain Batch's tally: one part, every pair counting as soon as it finishes."""

    part: Part
    pairs: PairTally

    @property
    def finished(self) -> set[int]:
        return self.pairs.finished

    def parts(self) -> Iterator[tuple[Part, PairTally]]:
        yield self.part, self.pairs

    def add(self, part: Part, pairs: PairTally) -> bool:
        """Always counts: each pair already counted as it finished."""
        return True

    def report(self) -> Report:
        return self.pairs.report()


@dataclass
class PerturbationTally:
    """An SPSA Batch's Perturbations played whole so far, each with its pairs' tally.

    Only whole Perturbations count, in every field of the report: a Perturbation left
    part-played goes back to the test and is played again with fresh signs.
    """

    perturbations: Sequence[Perturbation]
    whole: list[tuple[Perturbation, PairTally]] = field(default_factory=list)

    def parts(self) -> Iterator[tuple[Part, PairTally]]:
        for perturbation in self.perturbations:
            yield Part.of(perturbation), PairTally(pair_start=perturbation.pair_start)

    def add(self, part: Part, pairs: PairTally) -> bool:
        """Count the part's Perturbation if all its pairs finished. Returns whether they
        had."""
        if part.perturbation is None:
            raise ValueError("an SPSA Batch's part is one of its Perturbations")
        if len(pairs.finished) < part.pair_count:
            return False
        self.whole.append((part.perturbation, pairs))
        return True

    def _total(self) -> PairTally:
        """Every whole Perturbation's pairs, counted together."""
        total = PairTally(pair_start=0)
        for _, pairs in self.whole:
            total.absorb(pairs)
        return total

    @property
    def finished(self) -> set[int]:
        return self._total().finished

    def report(self) -> Report:
        results = [
            PerturbationResult(
                id=perturbation.id,
                signs={p.name: p.sign for p in perturbation.parameters},
                **pairs.results.model_dump(),
            )
            for perturbation, pairs in self.whole
        ]
        return self._total().report().model_copy(update={"perturbations": results})


def _option_value(value: OptionValue) -> str:
    """A tuned parameter's value as a UCI option takes it: a float written out in full,
    never in exponent notation, which engines' parsers rarely read."""
    if isinstance(value, int):
        return str(value)
    return format(Decimal(repr(value)), "f")


# fastchess's margin for a movetime, in milliseconds, before a move over it loses on time.
MOVETIME_MARGIN_MS = 250


def _time_control_options(tc: str) -> list[str]:
    """An engine's fastchess options for a Batch's time control: a movetime with
    `MOVETIME_MARGIN_MS` of margin, nodes and depth searched to with no clock, and a clock
    as fastchess reads it."""
    match parse_time_control(tc):
        case Clock():
            return [f"tc={tc}"]
        case Movetime(ms=ms):
            # Whole milliseconds as exact decimal seconds, however many digits they have.
            seconds = f"{ms // 1000}.{ms % 1000:03d}".rstrip("0").rstrip(".")
            return [f"st={seconds}", f"timemargin={MOVETIME_MARGIN_MS}"]
        case Nodes(nodes=nodes):
            return ["tc=inf", f"nodes={nodes}"]
        case Depth(depth=depth):
            return ["tc=inf", f"depth={depth}"]


def fastchess_command(  # noqa: PLR0913  # the Batch, its engines and the worker's setup
    fastchess: Path,
    batch: Batch,
    engines: tuple[Path, Path],
    tc: str,
    syzygy: Sequence[Path] = (),
    *,
    book: Path | None = None,
    affinity: Sequence[int] | None = None,
    part: Part | None = None,
    pgnout: Path | None = None,
) -> list[str]:
    """fastchess's arguments for a Batch between Dev's and Base's `engines`, played at
    `tc`: the test's time control scaled to this worker's speed, a clock, `MT=<ms>`,
    `N=<nodes>` or `D=<depth>`. They play the `part`'s pairs, all of the Batch's when
    not given; with a Perturbation, each engine gets its side's value of every tuned
    parameter.

    A Batch with a Book plays from `book`, the worker's verified copy of it: fastchess
    shuffles it with the Batch's opening seed and starts at the first pair played, so
    pair n plays position n of the shuffle, wrapping round, whichever Batch or
    Perturbation plays it. Without a Book, games start from the initial position.

    Each engine gets its side's `Threads` when that is more than the UCI default of one.
    A test that needs Syzygy tables adjudicates with the worker's, at `syzygy`.

    With an `affinity` CPU list, single-threaded games pin each game slot to one of its
    CPUs, both engines sharing it. fastchess pins nothing when an engine has more
    threads, and can't when there are more slots than CPUs, so then the list is left
    out.

    With `pgnout`, fastchess also appends each game to that PGN file as it ends."""
    dev_options = [f"option.Threads={batch.dev_threads}"] if batch.dev_threads > 1 else []
    base_options = [f"option.Threads={batch.base_threads}"] if batch.base_threads > 1 else []
    if batch.dev_hash is not None:
        dev_options.append(f"option.Hash={batch.dev_hash}")
    if batch.base_hash is not None:
        base_options.append(f"option.Hash={batch.base_hash}")
    dev_options.extend(
        f"option.{name}={value}" for name, value in parse_options(batch.dev_options).items()
    )
    base_options.extend(
        f"option.{name}={value}" for name, value in parse_options(batch.base_options).items()
    )
    pair_start, pair_count, perturbation = Part.all_of(batch) if part is None else part
    if perturbation is not None:
        for parameter in perturbation.parameters:
            dev_options.append(f"option.{parameter.name}={_option_value(parameter.dev)}")
            base_options.append(f"option.{parameter.name}={_option_value(parameter.base)}")
    dev, base = engines
    tablebases = []
    if batch.syzygy is not None and syzygy:
        tables = os.pathsep.join(str(directory) for directory in syzygy)
        tablebases = ["-tb", tables, "-tbpieces", str(batch.syzygy)]
    adjudication: list[str] = []
    if batch.resign is not None:
        adjudication.extend(
            [
                "-resign",
                f"movecount={batch.resign.move_count}",
                f"score={batch.resign.score}",
                f"twosided={'true' if batch.resign.two_sided else 'false'}",
            ]
        )
    if batch.draw is not None:
        adjudication.extend(
            [
                "-draw",
                f"movenumber={batch.draw.move_number}",
                f"movecount={batch.draw.move_count}",
                f"score={batch.draw.score}",
            ]
        )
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
            f"start={pair_start + 1}",  # fastchess counts from one
        ]
        openings = [
            "-variant", variant,
            "-openings", *book_options,
            "-srand", str(batch.opening_seed),
        ]  # fmt: skip  # one flag and its values per line, as fastchess documents them
    pgn = [] if pgnout is None else ["-pgnout", f"file={pgnout}"]
    time_control = _time_control_options(tc)
    return [
        str(fastchess),
        "-events", "file=-",
        "-concurrency", str(batch.concurrency),
        "-rounds", str(pair_count),
        "-games", "2",
        "-repeat",
        "-recover",
        *openings,
        *adjudication,
        *tablebases,
        *pinned,
        *pgn,
        "-engine", f"cmd={dev}", f"name={DEV}", *time_control, *dev_options,
        "-engine", f"cmd={base}", f"name={BASE}", *time_control, *base_options,
    ]  # fmt: skip  # one flag and its values per line, as fastchess documents them


async def play(  # noqa: PLR0913  # what to play, where it runs (its CPUs and directory) and its clock
    command: list[str],
    pairs: int,
    tally: PairTally,
    stop: anyio.Event,
    *,
    cpus: Sequence[int] | None = None,
    cwd: Path | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> RunTime:
    """Play `pairs` pairs with a `fastchess_command`, feeding `tally` as games finish.
    fastchess, and so every engine it starts, runs inside a hard mask over `cpus`, if
    given, and in the directory `cwd`, where it autosaves its `config.json`; the
    command's paths must not be relative to anywhere else.

    Setting `stop` ends fastchess. Returns how the run spent its time by `clock`, from
    fastchess starting until its output ends.
    """
    tail: deque[str] = deque(maxlen=_TAIL_LINES)
    async with await open_process(command, cpus=cpus, cwd=cwd) as process:
        if process.stdout is None:
            raise GamesError("fastchess has no stdout", "")
        timing = RunTime(clock)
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
                    event = json.loads(line)
                    tally.feed(event)
                    timing.feed(event)
                else:
                    tail.append(line.decode(errors="replace"))
            tasks.cancel_scope.cancel()
        timing.end()
        returncode = await process.wait()
    if returncode != 0 and not stop.is_set() and len(tally.finished) < pairs:
        raise GamesError(f"fastchess exited with {returncode}", "\n".join(tail))
    return timing
