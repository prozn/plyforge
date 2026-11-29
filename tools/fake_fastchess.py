"""A fake fastchess that replays a recorded stdout stream instead of playing games.

The streams in `fastchess_streams/` are real fastchess stdout captured with
`-events file=-`: event lines interleaved with the human-readable text. Only the
`move` events past the first few were trimmed to keep the files small. Each file
starts with the run it came from in its name:

- `six-pairs-dev-ahead.txt`: fastchess 1.8.3, `-rounds 6 -games 2 -repeat
  -concurrency 2`, engines `dev` and `base`, no book. fastchess's own summary:
  W 3, L 0, D 9, `Ptnml(0-2): [0, 0, 4, 1, 1]`.

The fake checks what a worker must get right before it would get a result from
the real thing: `-events file=-`, `-games 2 -repeat` (so each round is a pair), an
`-engine` with `cmd=` and `name=` for each name in the recording, and that each
`cmd` answers the UCI handshake. It replays
the requested number of `-rounds`, repeating the recording with renumbered games
when more are asked for than it holds.

To record a new stream, run a real fastchess release with the worker's flags
(see `plyforge_worker.games.fastchess_command`) and two engines that play legal
moves, such as small python-chess movers, capturing stdout:
`fastchess -events file=- -rounds N -games 2 -repeat -engine cmd=… name=dev …
-engine cmd=… name=base … > stream.txt`. Drop the `move` events past the first
few, and add the stream to the list above with fastchess's own summary of it.

`fake_fastchess(dir, stream)` writes a launcher that a worker runs like the real
binary.
"""

import json
import shlex
import subprocess
import sys
from pathlib import Path

STREAMS = Path(__file__).with_name("fastchess_streams")
SIX_PAIRS_DEV_AHEAD = STREAMS / "six-pairs-dev-ahead.txt"


def fake_fastchess(directory: Path, stream: Path = SIX_PAIRS_DEV_AHEAD) -> Path:
    """Write an executable that behaves like fastchess replaying `stream`."""
    launcher = directory / "fastchess"
    launcher.write_text(
        "#!/bin/sh\n"
        f"exec {shlex.quote(sys.executable)} {shlex.quote(__file__)} "
        f'--replay {shlex.quote(str(stream))} "$@"\n'
    )
    launcher.chmod(0o755)
    return launcher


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


def _handshake(cmd: str) -> None:
    try:
        result = subprocess.run(  # noqa: S603  # the engine the worker built, as fastchess would run it
            [cmd], input="uci\nquit\n", capture_output=True, text=True, timeout=10, check=False
        )
    except OSError as error:
        _fail(f"cannot start engine {cmd}: {error}")
        return
    if "uciok" not in result.stdout:
        _fail(f"engine {cmd} did not answer uciok")


def main(argv: list[str]) -> None:
    if len(argv) < 2 or argv[0] != "--replay":  # noqa: PLR2004  # --replay PATH
        _fail("usage: fake_fastchess.py --replay STREAM [fastchess args]")
    lines = Path(argv[1]).read_text().splitlines(keepends=True)
    args = argv[2:]

    if not any(g.get("file") == "-" for g in _option_groups(args, "-events")):
        _fail("expected -events file=-")
    # The recordings pair the two games of each round: same opening, colours swapped.
    if _single_value(args, "-games") != "2" or "-repeat" not in args:
        _fail("expected -games 2 -repeat")
    engines = {g.get("name"): g.get("cmd", "") for g in _option_groups(args, "-engine")}
    events = [json.loads(line) for line in lines if line.startswith('{"event":')]
    started = next(e for e in events if e["event"] == "tournament_started")
    for name in started["engines"]:
        if name not in engines:
            _fail(f"no -engine with name={name}")
        _handshake(engines[name])

    rounds_text = _single_value(args, "-rounds")
    rounds = int(rounds_text) if rounds_text else 1
    _replay(lines, events, rounds)


def _replay(lines: list[str], events: list[dict], rounds: int) -> None:
    """Write the recording, cut to `rounds` or repeated with renumbered games to reach it."""
    starts = [e for e in events if e["event"] == "game_started"]
    recorded_rounds = max(e["round"] for e in starts)
    games_per_round = len(starts) // recorded_rounds
    round_of = {e["game"]: e["round"] for e in starts}
    cycles = -(-rounds // recorded_rounds)
    for cycle in range(cycles):
        first, last = cycle == 0, cycle == cycles - 1
        for line in lines:
            if not line.startswith('{"event":'):
                if first:
                    sys.stdout.write(line)
                continue
            event = json.loads(line)
            match event["event"]:
                case "tournament_started" if first:
                    event["total_games"] = rounds * games_per_round
                case "tournament_finished" if last:
                    pass
                case _ if "game" in event:
                    game_round = round_of[event["game"]] + cycle * recorded_rounds
                    if game_round > rounds:
                        continue
                    if first:
                        sys.stdout.write(line)
                        continue
                    event["game"] += cycle * recorded_rounds * games_per_round
                    if "round" in event:
                        event["round"] = game_round
                case _:
                    continue
            sys.stdout.write(json.dumps(event, separators=(",", ":")) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
