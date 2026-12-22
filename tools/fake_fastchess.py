"""A fake fastchess that replays a recorded stdout stream instead of playing games.

The streams in `fastchess_streams/` are real fastchess stdout captured with
`-events file=-`: event lines interleaved with the human-readable text. Only the
`move` events past the first few were trimmed to keep the files small. Each file
starts with the run it came from in its name:

- `six-pairs-dev-ahead.txt`: fastchess 1.8.3, `-rounds 6 -games 2 -repeat
  -concurrency 2`, engines `dev` and `base`, no book. fastchess's own summary:
  W 3, L 0, D 9, `Ptnml(0-2): [0, 0, 4, 1, 1]`.
- `six-pairs-time-forfeits.txt`: as above with `-recover` at 2+0.02, against a `base`
  that sometimes sleeps past its clock. fastchess's own summary: W 5, L 1, D 6,
  `Ptnml(0-2): [0, 0, 3, 2, 1]`; base had 5 timeouts (`time_forfeit`).
- `six-pairs-crashes.txt`: as above, against a `base` that sometimes exits mid-game or
  plays an illegal move. fastchess's own summary: W 6, L 0, D 6,
  `Ptnml(0-2): [0, 0, 1, 4, 1]`; base crashed 5 times (`disconnect`) and played one
  illegal move (`illegal_move`).
- `six-pairs-pgn.txt`: fastchess 1.8.3, `-rounds 6 -games 2 -repeat -concurrency 2
  -recover -pgnout file=games.pgn` at 10+0.1, between two python-chess movers that
  play random legal moves, preferring captures. Its PGN output is
  `six-pairs-pgn.pgn`, written in the order games finished (game 11 before 10).
  fastchess's own summary: W 0, L 0, D 12, `Ptnml(0-2): [0, 0, 6, 0, 0]`.

The fake checks what a worker must get right before it would get a result from
the real thing: `-events file=-`, `-games 2 -repeat` (so each round is a pair), an
`-engine` with `cmd=` and `name=` for each name in the recording, that each
`cmd` answers the UCI handshake, that each engine `option.` has a name and a value,
that any `-variant` is one fastchess knows, and that any `-openings` names a Book
file that is there, with `format=epd` or `format=pgn`, a `start=` of at least 1 and
`-srand` when its order is random. It
doesn't play the Book's openings. With `-pgnout file=NAME` it appends each game's
recorded PGN to NAME as the game finishes, which needs a stream recorded with its PGN
beside it (`<stream>.pgn`); games replayed past the recording get their `GameId` and
`Round` tags renumbered as their events are. It replays the requested number of `-rounds`,
repeating the recording with renumbered games when more are asked for than it holds.

To record a new stream, run a real fastchess release with the worker's flags
(see `plyforge_worker.games.fastchess_command`) and two engines that play legal
moves, such as small python-chess movers, capturing stdout:
`fastchess -events file=- -rounds N -games 2 -repeat -engine cmd=… name=dev …
-engine cmd=… name=base … > stream.txt`, adding `-pgnout file=stream.pgn` to record
its PGN too. Drop the `move` events past the first
few, and add the stream to the list above with fastchess's own summary of it.

Like the real thing, a run that finishes leaves fastchess's autosaved tournament state,
`config.json`, in its working directory. The fake writes `two-pairs-config.json`
there: the file a real fastchess 1.8.3 left after `-rounds 2 -games 2 -repeat
-concurrency 2 -recover` at 10+0.1 between two python-chess movers, with the engines'
`cmd` paths replaced by `/path/to/engine`.

`fake_fastchess(dir, stream)` writes a launcher that a worker runs like the real
binary. `recorded_args(dir)` is what the last run was given, and `recorded_runs(dir)`
what each run was given, in order. On Linux, `recorded_masks(dir)` is the CPUs each run
and its engines could run on. To stage what a worker must survive, `pause_after`
pauses for `pause_seconds` once that many games have finished, as a long game would,
and `exit_after` makes fastchess fail with exit status 1 once that many games have
finished. Games count from each run's start, and `run` limits the staging to that run,
counting from 1, such as one Perturbation of an SPSA Batch.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from plyforge_protocol.pgn import GAME_ID_TAG, game_id, games

STREAMS = Path(__file__).with_name("fastchess_streams")
SIX_PAIRS_DEV_AHEAD = STREAMS / "six-pairs-dev-ahead.txt"
SIX_PAIRS_TIME_FORFEITS = STREAMS / "six-pairs-time-forfeits.txt"
SIX_PAIRS_CRASHES = STREAMS / "six-pairs-crashes.txt"
SIX_PAIRS_PGN = STREAMS / "six-pairs-pgn.txt"
# What real fastchess autosaves into its working directory.
AUTOSAVED_CONFIG = STREAMS / "two-pairs-config.json"
AUTOSAVE_FILE = "config.json"
# Where the launcher writes the arguments it was run with, one per line.
ARGS_FILE = "fastchess.args"
# Where it appends them on every run, each run's ending with a blank line.
RUNS_FILE = "fastchess.runs"
# Where the fake appends each run's `Masks`, one JSON object a line.
MASKS_FILE = "fastchess.masks"
VARIANTS = frozenset({"standard", "fischerandom"})


@dataclass(frozen=True)
class Staging:
    """When to pause or fail, counted in finished games; 0 never does. A `run` of 0
    stages every run, and any other number only that run, counting from 1."""

    pause_after: int = 0
    pause_seconds: float = 0.0
    exit_after: int = 0
    run: int = 0

    def after_game(self, finished: int) -> None:
        sys.stdout.flush()
        if finished == self.pause_after:
            time.sleep(self.pause_seconds)
        if finished == self.exit_after:
            sys.stderr.write("fake fastchess: staged failure\n")
            raise SystemExit(1)


def fake_fastchess(
    directory: Path, stream: Path = SIX_PAIRS_DEV_AHEAD, staging: Staging | None = None
) -> Path:
    """Write an executable that behaves like fastchess replaying `stream`."""
    staging = staging or Staging()
    launcher = directory / "fastchess"
    staged = (
        f"--stage {staging.pause_after} {staging.pause_seconds} {staging.exit_after} "
        f"{staging.run} {shlex.quote(str(directory / RUNS_FILE))}"
    )
    runs = shlex.quote(str(directory / RUNS_FILE))
    launcher.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" > {shlex.quote(str(directory / ARGS_FILE))}\n'
        f'printf "%s\\n" "$@" "" >> {runs}\n'
        f"exec {shlex.quote(sys.executable)} {shlex.quote(__file__)} "
        f'--replay {shlex.quote(str(stream))} {staged} "$@"\n'
    )
    launcher.chmod(0o755)
    return launcher


def recorded_args(directory: Path) -> list[str]:
    """The arguments that the launcher written by `fake_fastchess(directory)` was last
    run with."""
    return (directory / ARGS_FILE).read_text().splitlines()


def recorded_runs(directory: Path) -> list[list[str]]:
    """The arguments of every run of the launcher written by `fake_fastchess(directory)`,
    in order."""
    runs = directory / RUNS_FILE
    if not runs.is_file():
        return []
    return [run.splitlines() for run in runs.read_text().split("\n\n") if run]


class Masks(TypedDict):
    """The CPUs one run could use, and those each of its engines could, Dev's first."""

    fastchess: list[int]
    engines: list[list[int]]


def recorded_masks(directory: Path) -> list[Masks]:
    """Each run's CPUs, in the order the runs started their engines (Linux only)."""
    return [json.loads(line) for line in (directory / MASKS_FILE).read_text().splitlines()]


def _fail(message: str) -> None:
    sys.stderr.write(f"fake fastchess: {message}\n")
    raise SystemExit(1)


def _option_groups(args: list[str], flag: str) -> list[dict[str, str]]:
    """The `key=value` pairs following each occurrence of `flag`."""
    groups = []
    for i, arg in enumerate(args):
        if arg != flag:
            continue
        group = {}
        for value in args[i + 1 :]:
            if value.startswith("-"):
                break
            key, _, rest = value.partition("=")
            group[key] = rest
        groups.append(group)
    return groups


def _single_value(args: list[str], flag: str) -> str | None:
    return args[args.index(flag) + 1] if flag in args else None


def _cpus_of(pid: int) -> list[int]:
    return sorted(os.sched_getaffinity(pid)) if sys.platform == "linux" else []


def _handshake(cmd: str) -> list[int]:
    """Check the engine answers `uci`; returns the CPUs it may run on (Linux only)."""
    try:
        with subprocess.Popen(  # noqa: S603  # the engine the worker built, as fastchess would run it
            [cmd], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        ) as engine:
            cpus = _cpus_of(engine.pid)
            try:
                output, _ = engine.communicate("uci\nquit\n", timeout=10)
            except subprocess.TimeoutExpired:
                engine.kill()  # or leaving the block waits for it for ever
                raise
    except OSError as error:
        _fail(f"cannot start engine {cmd}: {error}")
        return []
    if "uciok" not in output:
        _fail(f"engine {cmd} did not answer uciok")
    return cpus


def _check_openings(openings: dict[str, str], args: list[str]) -> None:
    """The Book is a file that is there, in a format fastchess reads, starting at a
    position it can count to, and shuffled by a seed when its order is random."""
    if not Path(openings.get("file", "")).is_file():
        _fail(f"no opening book at {openings.get('file')!r}")
    if openings.get("format") not in {"epd", "pgn"}:
        _fail("expected -openings format=epd or format=pgn")
    if openings.get("order") == "random" and _single_value(args, "-srand") is None:
        _fail("expected -srand with order=random")
    start = openings.get("start", "1")
    if not start.isdigit() or int(start) < 1:
        _fail("expected -openings start= of at least 1")


def _recorded_pgn(stream: Path) -> dict[int, str]:
    """The PGN recorded beside `stream`, by `GameId`."""
    recording = stream.with_suffix(".pgn")
    if not recording.is_file():
        _fail(f"-pgnout needs a stream recorded with its PGN, {recording.name}")
    return {
        found: game for game in games(recording.read_text()) if (found := game_id(game)) is not None
    }


@dataclass(frozen=True)
class PgnOut:
    """Where `-pgnout` writes, if anywhere, and the recorded games it writes there."""

    path: Path | None = None
    games: dict[int, str] | None = None

    def write(self, recorded_id: object, offset: int, round_: int) -> None:
        """Write the recorded game `recorded_id` as `GameId` `recorded_id + offset`, in
        round `round_`."""
        if self.path is None or self.games is None or not isinstance(recorded_id, int):
            return
        game = self.games[recorded_id]
        game = GAME_ID_TAG.sub(f'[GameId "{recorded_id + offset}"]', game)
        game = re.sub(r'(?m)^\[Round "\d+"\]$', f'[Round "{round_}"]', game)
        with self.path.open("a") as file:
            file.write(game)


def _pgnout(args: list[str], stream: Path) -> PgnOut:
    groups = _option_groups(args, "-pgnout")
    if not groups:
        return PgnOut()
    if not groups[0].get("file"):
        _fail("expected -pgnout file=NAME")
    return PgnOut(Path(groups[0]["file"]), _recorded_pgn(stream))


def main(argv: list[str]) -> None:
    if argv[:1] != ["--replay"] or argv[2:3] != ["--stage"]:
        _fail("usage: fake_fastchess.py --replay STREAM --stage P S E RUN RUNS [fastchess args]")
    lines = Path(argv[1]).read_text().splitlines(keepends=True)
    staging = Staging(int(argv[3]), float(argv[4]), int(argv[5]), int(argv[6]))
    # The launcher recorded this run before starting it.
    this_run = len(recorded_runs(Path(argv[7]).parent))
    if staging.run not in {0, this_run}:
        staging = Staging()
    args = argv[8:]

    if not any(g.get("file") == "-" for g in _option_groups(args, "-events")):
        _fail("expected -events file=-")
    # The recordings pair the two games of each round: same opening, colours swapped.
    if _single_value(args, "-games") != "2" or "-repeat" not in args:
        _fail("expected -games 2 -repeat")
    variant = _single_value(args, "-variant")
    if variant is not None and variant not in VARIANTS:
        _fail(f"unknown -variant {variant!r}")
    for openings in _option_groups(args, "-openings"):
        _check_openings(openings, args)
    engine_groups = _option_groups(args, "-engine")
    for group in engine_groups:
        for key, value in group.items():
            if key.startswith("option.") and (key == "option." or not value):
                _fail(f"expected option.NAME=VALUE, not {key}={value}")
    engines = {g.get("name"): g.get("cmd", "") for g in engine_groups}
    events = [json.loads(line) for line in lines if line.startswith('{"event":')]
    started = next(e for e in events if e["event"] == "tournament_started")
    masks: Masks = {"fastchess": _cpus_of(0), "engines": []}
    for name in started["engines"]:
        if name not in engines:
            _fail(f"no -engine with name={name}")
        masks["engines"].append(_handshake(engines[name]))
    with Path(argv[7]).with_name(MASKS_FILE).open("a") as file:
        file.write(json.dumps(masks) + "\n")

    pgnout = _pgnout(args, Path(argv[1]))
    rounds_text = _single_value(args, "-rounds")
    rounds = int(rounds_text) if rounds_text else 1
    _replay(lines, events, rounds, staging, pgnout)
    Path(AUTOSAVE_FILE).write_text(AUTOSAVED_CONFIG.read_text())


def _renumber(event: dict, offset: int, round_: int) -> None:
    """Move a recorded game event `offset` games on, into round `round_`."""
    event["game"] += offset
    if "round" in event:
        event["round"] = round_
    if isinstance(event.get("pgn_game_id"), int):
        event["pgn_game_id"] += offset


def _replay(
    lines: list[str],
    events: list[dict],
    rounds: int,
    staging: Staging,
    pgnout: PgnOut,
) -> None:
    """Write the recording, cut to `rounds` or repeated with renumbered games to reach it."""
    starts = [e for e in events if e["event"] == "game_started"]
    recorded_rounds = max(e["round"] for e in starts)
    games_per_round = len(starts) // recorded_rounds
    round_of = {e["game"]: e["round"] for e in starts}
    cycles = -(-rounds // recorded_rounds)
    finished = 0
    for cycle in range(cycles):
        first, last = cycle == 0, cycle == cycles - 1
        # What renumbers this cycle's games, and their PGN `GameId`s with them.
        offset = cycle * recorded_rounds * games_per_round
        for line in lines:
            if not line.startswith('{"event":'):
                if first:
                    sys.stdout.write(line)
                continue
            event = json.loads(line)
            recorded_id = event.get("pgn_game_id")
            verbatim = False
            match event["event"]:
                case "tournament_started" if first:
                    event["total_games"] = rounds * games_per_round
                case "tournament_finished" if last:
                    pass
                case _ if "game" in event:
                    game_round = round_of[event["game"]] + cycle * recorded_rounds
                    if game_round > rounds:
                        continue
                    verbatim = first
                    if not first:
                        _renumber(event, offset, game_round)
                case _:
                    continue
            sys.stdout.write(line if verbatim else json.dumps(event, separators=(",", ":")) + "\n")
            if event["event"] == "game_finished":
                pgnout.write(recorded_id, offset, game_round)
                finished += 1
                staging.after_game(finished)
        sys.stdout.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
