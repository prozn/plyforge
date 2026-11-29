"""Playing a Batch's games through fastchess and counting them into pentanomial pairs."""

import json
import logging
import subprocess
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import anyio
from anyio.streams.buffered import BufferedByteReceiveStream

from plyforge_protocol import Report, Termination

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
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
    swapped. A pair counts once both of its games have finished.
    """

    pair_start: int
    pentanomial: list[int] = field(default_factory=lambda: [0] * 5)
    wins: int = 0
    losses: int = 0
    draws: int = 0
    endings: Counter[Termination] = field(default_factory=Counter)
    _games: dict[int, tuple[int, str]] = field(default_factory=dict)
    _points: dict[int, list[float]] = field(default_factory=dict)

    def feed(self, event: dict[str, object]) -> bool:
        """Take one event; returns whether it finished a pair."""
        match event:
            case {
                "event": "game_started",
                "game": int(game),
                "round": int(round_),
                "white": str(white),
            }:
                self._games[game] = (round_, "white" if white == DEV else "black")
            case {"event": "game_finished", "game": int(game), "result": str(result)}:
                return self._finish(game, result, event.get("termination"))
        return False

    def _finish(self, game: int, result: str, termination: object) -> bool:
        if game not in self._games:
            return False
        round_, colour = self._games.pop(game)
        points = _DEV_POINTS.get((result, colour))
        if points is None:  # "*": the game has no result
            return False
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
        pair = self._points.setdefault(round_, [])
        pair.append(points)
        if len(pair) < 2:  # noqa: PLR2004  # two games make a pair
            return False
        del self._points[round_]
        self.pentanomial[int(sum(pair) * 2)] += 1
        return True

    def report(self) -> Report:
        return Report(
            pentanomial=list(self.pentanomial),
            wins=self.wins,
            losses=self.losses,
            draws=self.draws,
            endings=dict(self.endings),
        )


def fastchess_command(fastchess: Path, batch: Batch, dev: Path, base: Path) -> list[str]:
    """fastchess's arguments for a Batch. Without a Book, games start from the initial position."""
    return [
        str(fastchess),
        "-events", "file=-",
        "-concurrency", str(batch.concurrency),
        "-rounds", str(batch.pair_count),
        "-games", "2",
        "-repeat",
        "-recover",
        "-engine", f"cmd={dev}", f"name={DEV}", f"tc={batch.tc}",
        "-engine", f"cmd={base}", f"name={BASE}", f"tc={batch.tc}",
    ]  # fmt: skip  # one flag and its values per line, as fastchess documents them


async def play(
    fastchess: Path,
    batch: Batch,
    dev: Path,
    base: Path,
    on_pair: Callable[[PairTally], Awaitable[bool]],
) -> PairTally:
    """Play the Batch. After each finished pair, `on_pair` says whether to carry on."""
    tally = PairTally(pair_start=batch.pair_start)
    tail: deque[str] = deque(maxlen=_TAIL_LINES)
    command = fastchess_command(fastchess, batch, dev, base)
    async with await anyio.open_process(
        command, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT
    ) as process:
        if process.stdout is None:
            raise GamesError("fastchess has no stdout", "")
        lines = BufferedByteReceiveStream(process.stdout)
        stopped = False
        while True:
            try:
                line = await lines.receive_until(b"\n", _MAX_LINE)
            except anyio.IncompleteRead, anyio.EndOfStream:
                break
            if not line.startswith(EVENT_PREFIX):
                tail.append(line.decode(errors="replace"))
                continue
            if tally.feed(json.loads(line)) and not await on_pair(tally):
                stopped = True
                process.terminate()
                break
        returncode = await process.wait()
    if returncode != 0 and not stopped and sum(tally.pentanomial) < batch.pair_count:
        raise GamesError(f"fastchess exited with {returncode}", "\n".join(tail))
    return tally
