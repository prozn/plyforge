# What fastchess can do

Research for [#6](https://github.com/prozn/plyforge/issues/6). Researched 2026-11-26.

**Sources** (all primary, read at a pinned commit, no code executed):

- fastchess `master` at [`07fc150`](https://github.com/Disservin/fastchess/tree/07fc150ac666f0c4e590810d63bce4d280ef8d2e) (2026-11-25). Latest release is [`v1.8.3-alpha`](https://github.com/Disservin/fastchess/releases/tag/v1.8.3-alpha) (tag commit `d7b47e8`, published 2026-11-07). Below, `FC:` is `https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/`.
- OpenBench `master` at [`8b53673`](https://github.com/AndyGrant/OpenBench/tree/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c) (2026-11-17). Below, `OB:` is `https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/`.

## Answer in brief

fastchess covers every match-running feature Plyforge needs: pentanomial stats, resign, draw, max-moves and Syzygy adjudication, EPD and PGN books with a start index and seed, concurrency with CPU affinity, per-engine UCI options and limits, and extended PGN output. Since `v1.8.3-alpha` it also has a **machine-readable NDJSON event stream (`-events`)**, so a worker no longer has to scrape the human-readable text the way OpenBench does. It ships static release binaries for Linux (x86-64, arm64, risc-v), macOS (x86-64, arm64) and Windows (x86-64, arm64). OpenBench does not use those binaries: each worker downloads source for a server-configured repo and ref (by default the fork `AndyGrant/fastchess@master`, min version 1.8.1), builds it with `make`, and parses the `Finished game` lines on stdout to build pentanomial pairs itself.

## Pentanomial results

- `-report penta=(true|false)`, default true, reports pentanomial statistics in the fastchess output format ([FC:man.md L193-194](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L193-L194)).
- Pairs are the games of one round, which share an opening (`-rounds N`, `-games 2` / `-repeat`; [FC:man.md L37-44](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L37-L44)). The scoreboard counts the six pair outcomes WW, WD, WL, DD, LD, LL once a pair completes ([FC:app/src/matchmaking/scoreboard.hpp L116-138](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/matchmaking/scoreboard.hpp#L116-L138)).
- The printed line is `Ptnml(0-2): [LL, LD, WL+DD, WD, WW], WL/DD Ratio: x` ([FC:app/src/matchmaking/output/output_fastchess.hpp L131-133, L214-220](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/matchmaking/output/output_fastchess.hpp#L131-L133)). It is printed every `-ratinginterval` games (default 10; [FC:man.md L187-188](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L187-L188)), with Elo, nElo, LOS and, when `-sprt` is set, `LLR: x (y%) bounds elo` (same file L81-84).
- fastchess also runs its own SPRT (`-sprt elo0= elo1= alpha= beta= model=normalized|logistic|bayesian`, [FC:man.md L46-52](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L46-L52)) and stops at H0/H1. In a distributed setup the server owns the SPRT, so workers should not pass `-sprt`.
- **Neither the event stream nor the `Finished game` line carries pentanomial counts.** A worker builds pairs itself from per-game results (as OpenBench does, see below) or scrapes the periodic `Ptnml` text.

## Adjudication

From [FC:man.md L99-133](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L99-L133):

- **Resign:** `-resign movecount=N score=CP [twosided=true|false]`.
- **Draw:** `-draw movenumber=N movecount=N score=CP`.
- **Max moves:** `-maxmoves N` adjudicates a draw.
- **Syzygy:** `-tb PATHS` (colon-separated, semicolon on Windows; only WDL files needed), `-tbpieces N`, `-tbignore50`, `-tbadjudicate BOTH|WIN_LOSS|DRAW`. fastchess probes the tables itself (it calls Pyrrhic, see commit [`5d85aeb`](https://github.com/Disservin/fastchess/commit/5d85aeb)). Passing `SyzygyPath` to the engine is separate, via `option.SyzygyPath=`.

The man page's own Fishtest-style example is `-resign movecount=3 score=600 -draw movenumber=34 movecount=8 score=20` ([FC:man.md L283-293](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L283-L293)).

## Opening books

- `-openings file=NAME format=(epd|pgn) [order=sequential|random] [plies=N] [start=N]`, plus `-srand SEED` for random order ([FC:man.md L137-146](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L137-L146)). There are readers for EPD and PGN only ([FC:app/src/game/book/](https://github.com/Disservin/fastchess/tree/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/game/book)), so no Polyglot `.bin` support.
- `start` plus a fixed `-srand` gives each worker a disjoint, reproducible slice of the book. That is how OpenBench shards a book across workers.
- `-variant fischerandom` plays FRC/DFRC ([FC:man.md L63-67](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L63-L67)).
- On master, after the release: an opening position that can't be played is now skipped ([`07fc150`](https://github.com/Disservin/fastchess/commit/07fc150ac666f0c4e590810d63bce4d280ef8d2e)).

## Concurrency and CPU

- `-concurrency N` is capped at the hardware thread count unless `-force-concurrency` is given. Zero or a negative N means "hardware threads minus |N|" ([FC:app/src/cli/sanitize.cpp L41-50](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/cli/sanitize.cpp#L41-L50)). On Windows below 11, more than 63 games at once triggers a warning (same file, L52+).
- `-use-affinity [CPUS]` pins engines to cores ([FC:man.md L258-261](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L258-L261)).
- The README says it has been tested with up to 250 threads and TCs as short as 0.2+0.002s ([FC:README.md](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/README.md)).
- Timeouts can be set with `-startup-ms`, `-ucinewgame-ms` and `-ping-ms`. Crashed engines are restarted with `-recover`. State is saved with `-autosaveinterval` / `-config` (resume) ([FC:man.md L198-211, L263-270](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L198-L211)).

## Per-engine options

`-engine` (one engine) or `-each` (both) take `cmd=`, `name=`, `args="…"`, `dir=`, `proto=uci` (UCI only), `restart=on|off`, `option.NAME=VALUE`, and these limits: `tc=moves/min:sec+inc`, `st=`, `nodes=`, `plies=`/`depth=`, `timemargin=` ([FC:man.md L80-97](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L80-L97)). Each engine can have its own TC, which is what NPS scaling needs (OpenBench scales the TC per engine).

`--compliance ENGINE [ARGS]` checks that an engine follows UCI ([FC:man.md L215-216](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L215-L216)). That could be useful as a step after a worker builds an engine.

## Output and machine-readable modes

1. **`-events file=(NAME|-) [info=true] [interval=MS]`: NDJSON event stream.** It was added in [#1076 / `35ae4be`](https://github.com/Disservin/fastchess/commit/35ae4be) and is included in `v1.8.3-alpha`. Spec: [FC:man.md L249-256](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L249-L256).
   - It writes one JSON object per line, to a file or to stdout. On stdout every event line starts with `{"event":`, which normal output never does, so events and normal output can share a pipe.
   - A separate thread writes and flushes the events, so a slow reader never stalls games ([FC:app/src/core/events/events.cpp](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/core/events/events.cpp)).
   - It is versioned: `tournament_started` carries `schema` (currently `1`), which is bumped only when a field is removed or renamed ([FC:app/src/core/events/events.hpp](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/core/events/events.hpp)).
   - Events: `tournament_started` (version, engines, total_games, games_played, resumed, variant, type, concurrency, sprt, pgn), `game_started` (game, round, white, black, start_fen, opening moves, clocks, tc), `move`, `thinking` (only with `info=true`, throttled), `game_finished` (game, result, termination, reason, plies, pgn_game_id), `game_aborted`, and `tournament_finished` (reason such as `sprt_h0`/`sprt_h1`/`error`, resumable) ([FC:app/src/matchmaking/tournament/base/tournament.cpp L129-160, L271-328](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/matchmaking/tournament/base/tournament.cpp#L129-L160)).
   - Each `game_started` gets exactly one `game_finished` or `game_aborted`.
   - `termination` is one of `normal`, `adjudication`, `time_forfeit`, `illegal_move`, `disconnect`, `stall`, `interrupted` ([FC:app/src/matchmaking/game_events.hpp L30-50](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/matchmaking/game_events.hpp#L30-L50)). That maps directly onto crash, time-loss and illegal-move counters.
   - Scores are `{"cp":N}` / `{"mate":N}` from White's point of view, and times are in ms. With events enabled, PGN games get a `[GameId "N"]` tag, so PGNs can be joined to events.
   - It is not saved into `-config`.
2. **Human-readable text** (`-output fastchess`, the default): `Started game …`, `Finished game ID (W vs B): RESULT {reason}` ([FC:output_fastchess.hpp L90-102](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/matchmaking/output/output_fastchess.hpp#L90-L102)), periodic Elo/Ptnml blocks, and `Tournament finished`. Its format is not versioned.
3. **`-output cutechess`**: a cutechess-cli-compatible text format, for older tools.
4. **`-testEnv`**: "running in OpenBench/Fishtest". In the source, its only effect is to put a multi-line warning on one line, joined with ` :: ` ([FC:app/src/matchmaking/match/match.cpp L144, L806, L835](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/matchmaking/match/match.cpp#L144)).
5. **`-strict`** exits with code 1 on any warning. The process exit code is `EXIT_FAILURE` on abnormal termination ([FC:app/src/main.cpp L43-71](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/src/main.cpp#L43-L71)).
6. **PGN** (`-pgnout`): notation san/lan/uci. It can also record nodes, seldepth, nps, hashfull, tbhits, pv, timeleft and latency, offers a `min` format, and `match_line=REGEX` copies matching engine output lines into the PGN. `-epdout` writes final positions, and `-crc32 pgn=true` adds a checksum ([FC:man.md L153-185, L218](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/man.md#L153-L185)).

**Reliability verdict:** parse `-events` and not the text. It is documented, versioned, has a guaranteed line prefix and closed enums, and reports results per game. Pentanomial pairs still have to be built by the worker from `game_finished` plus `round` (from `game_started`), or by mapping game IDs to pairs the way OpenBench does.

## Distribution

- Releases are built by tag-triggered CI as **statically linked** binaries ([FC:RELEASE.md](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/RELEASE.md), [FC:.github/workflows/release.yml](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/.github/workflows/release.yml)). Linux builds run in Alpine 3.22 containers, and `build=release` links with `-static -static-libgcc -static-libstdc++` for `-march=x86-64` ([FC:.github/workflows/artifacts.yml L20-56](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/.github/workflows/artifacts.yml#L20-L56), [FC:app/Makefile L127-139](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/app/Makefile#L127-L139)).
- `v1.8.3-alpha` assets: `fastchess-linux-x86-64.tar`, `fastchess-linux-arm64.tar`, `fastchess-linux-risc-v.tar`, `fastchess-mac-x86-64.tar`, `fastchess-mac-arm64.tar`, `fastchess-windows-x86-64.zip`, `fastchess-windows-arm64.zip` (from `gh release view v1.8.3-alpha -R Disservin/fastchess`). Every tag is marked `-alpha`. Recent releases: v1.8.0 (2026-01-28), v1.8.1/v1.8.2 (2026-07), v1.8.3 (2026-11-07).
- Building from source needs GCC ≥ 7.3 or Clang ≥ 8 and `make -j` ([FC:README.md](https://github.com/Disservin/fastchess/blob/07fc150ac666f0c4e590810d63bce4d280ef8d2e/README.md)). Builds for each commit are available as CI artifacts.
- License: MIT. Building with optional `ZLIB=true` (gzip logs) pulls in LGPL gzstream.
- `-version` prints the version.

## How OpenBench workers obtain and drive fastchess

**Obtaining it** ([OB:Client/worker.py L951-1022](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L951-L1022)):

1. The worker POSTs to `clientMatchRunnerVersionRef` and gets back `fastchess_min_version`, `fastchess_repo_url` and `fastchess_repo_ref` ([OB:OpenBench/views.py L731-733](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L731-L733)). The defaults are `1.8.1`, **`https://github.com/AndyGrant/fastchess`** (a fork, not upstream) and `master` ([OB:Config/config.json L6-8](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Config/config.json#L6-L8)). This research did not check how the fork differs from upstream.
2. If `./fastchess-ob` already exists and reports a version at or above the minimum, the worker uses it. To get the version it runs the binary with `--version` / `version` / `-v` / `-version` and regex-matches the output.
3. Otherwise it downloads `<repo>/archive/<ref>.zip`, runs `make -j CXX=<cxx>` in it, and moves the result to `fastchess-ob`. So every worker needs a C++ toolchain. OpenBench never uses release binaries.

**Driving it**: `build_runner_command` ([OB:Client/worker.py L1281-1291](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1281-L1291)) puts together these flags from `MatchRunner` (L429-545):

- `-recover -variant standard|fischerandom -testEnv`. The variant is guessed from the book name containing FRC, 960 or FISCHER.
- `-concurrency C -rounds R -games 2`. `-games 1` is used only for DATAGEN without reverses.
- `-resign <win_adj>`, `-draw <draw_adj>` (the test's raw flag strings), `-tb <path>` if the worker has Syzygy, and `-tbpieces N`.
- One `-engine dir=Engines/ cmd=./X proto=uci <scaled tc> option.K=V … name=<engine>-dev|base` per side. Options include `SyzygyPath` / `SyzygyProbeLimit` and the SPSA parameter values for that runner.
- `-openings file=Books/<book> format=<ext> order=random start=<book_index + runner_idx*pairs> -srand <book_seed>`.
- `-pgnout file=PGNs/<test>.<result>.<time>.<idx>.pgn seldepth=true nodes=true match_line='^info string pgncomment .*'`.

A worker may launch several fastchess processes ("runners") at once, each with its own `runner_idx`.

**Parsing the output** ([OB:Client/worker.py L547-594, L1293-1338](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L547-L594)):

- The worker reads stdout line by line. For each `Finished game` line it takes the game number and result string by token position (`tokens[2]`, `tokens[6]`), and maps game `g` to the pair `(g-1, g)` or `(g, g+1)` by parity.
- When both games of a pair are in, it updates the trinomial and pentanomial counts.
- It counts crashes, time losses and illegal moves by substring-matching the reason text: `disconnect`/`stalls`, `on time`, `illegal`.
- Each time a pair completes, the counts are queued. They are sent to the server every `REPORT_INTERVAL`, or as a heartbeat.
- After the run, PGN `Termination` headers are scanned for errors to report, and the PGNs are uploaded.
- This scraping depends on the text format and on fastchess's game numbering. The `-events` stream (available since 1.8.3) is the robust replacement. OpenBench's code predates it.

## Implications for Plyforge

- Use upstream release binaries, pinned per instance, so workers need no C++ toolchain just for fastchess. Building from source stays as a fallback for platforms without a binary. Engines are still compiled with `make`.
- Require fastchess ≥ 1.8.3 and drive it with `-events file=-` (or a file). Build pentanomial pairs in the worker from `game_started.round` plus `game_finished.result`, and use `termination` for error counters.
- The server owns SPRT, so workers don't pass `-sprt`. Book sharding uses `start` plus a fixed `-srand`. Each engine gets its own `tc` for NPS scaling. Pass `-tb` only when the worker declares Syzygy.
- Open question for the spec: whether the upstream fork difference (`AndyGrant/fastchess`) holds anything Plyforge needs. This research didn't check.
