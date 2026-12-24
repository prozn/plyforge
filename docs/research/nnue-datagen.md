# NNUE training-data generation (datagen)

This note asks how chess engines generate NNUE training data, and whether a plyforge instance could spread that work across its workers for any engine. It was gathered on 2026-12-20 for the Datagen run design (see [ADR 0007](../adr/0007-datagen-runs-use-the-engines-own-datagen.md)). No code was run.

Each statement is marked:
- **[V]** verified in source or official docs.
- **[I]** inferred.

Sources:

| Project | Commit or page | What was read |
|---|---|---|
| mudskipper `prozn/mudskipper` | `49cea4f` | cloned and read |
| OpenBench `AndyGrant/OpenBench` | `67eb3a6` | source |
| bullet `jw1912/bullet` | — | source and docs |
| Viridithas, Stormphrax, Monty | — | source |
| montytest `official-monty/montytest` | — | source |
| PlentyChess, Avalanche, Berserk | — | through the GitHub API |
| Stockfish | `tools` branch | docs |

Avalanche's `docs/DATAGEN.md` and Berserk's 2026 genfens plan read as agent-written, so treat them as evidence about one engine each.

## Answer in brief

- **No standard command.** No two engines share a command line for their own self-play datagen.
- **One shared convention: OpenBench's `genfens`.** About 60 engines implement it. The engine prints random openings, a match runner plays the games, and PGN is converted afterwards.
- **viriformat** is the most common format among people who generate their own data. It is game-ordered, about 4 bytes a position, has no file header, and files concatenate cleanly. bullet reads it directly.
- **Two distributed designs exist:**
  - OpenBench: `genfens`, then fastchess, then PGN. It needs no engine changes.
  - montytest: the engine's own datagen binary, uploading its own format.

  Plyforge follows montytest's pattern ([ADR 0007](../adr/0007-datagen-runs-use-the-engines-own-datagen.md)).

## 1. How engines invoke datagen

| Engine | Command | Seed | Output |
|---|---|---|---|
| mudskipper [V] | `mudskipper datagen <threads> <games\|0> <out-dir>`, in builds with `FEATURES=datagen` | wall-clock nanoseconds, printed but not settable | viriformat, `<out-dir>/<thread>.vf`, appended to |
| Viridithas [V] | `viridithas datagen --games N --threads N --nodes N [--dfrc] [--book PATH] [--tbs PATH]` | OS-seeded `rand::rng()` per thread, can't be reproduced | `data/<run_id>/thread_<id>.bin` |
| Stormphrax [V] | `stormphrax datagen <marlinformat\|viriformat\|fen> <standard\|dfrc> <path> [threads] [syzygy]` | random, printed, one seed derived per thread | runs until stopped, node limits compiled in |
| Monty [V] | separate binary: `datagen -t threads -n nodes -o out -g games [-b book.epd] [--policy-data]` | — | Monty's own binpack |
| Avalanche [V] | `datagen <threads> [book] key=value…` (`nodes=`, `seed=`, `positions=`, `out=`, `format=viri\|bullet`) | settable | viri or bullet |
| Stockfish tools [V] | `generate_training_data depth 3 count N output_file_name X data_format binpack seed 42 …` | settable | binpack |

Links: [Viridithas cli.rs](https://github.com/cosmobobak/viridithas/blob/master/src/cli.rs), [Stormphrax main.cpp](https://github.com/Ciekce/Stormphrax/blob/main/src/main.cpp), [Monty datagen crate](https://github.com/official-monty/Monty/tree/master/crates/datagen), [Avalanche DATAGEN.md](https://github.com/SnowballSH/Avalanche/blob/main/docs/DATAGEN.md), [Stockfish generate_training_data](https://github.com/official-stockfish/Stockfish/blob/tools/docs/generate_training_data.md).

### mudskipper in detail [V]

- **Run settings are compile-time constants** in `src/tools/datagen/game.rs`:
  - 8 MB hash per thread.
  - 8 or 9 uniformly random opening plies. The game is discarded if those plies end it, or if a 50k-node check search scores it above 1000 cp.
  - Soft 10k / hard 80k nodes per move.
  - Win adjudication at 2500 cp for 4 plies; draw adjudication within 4 cp for 12 plies.
  - No book, DFRC or tablebases.
- **No filtering at datagen.** Every searched position is stored, with mate scores as ±32767. Filtering happens at splat time.
- **Progress lines** on stdout, every 10 s: `games {g} positions {p} positions/s {r} elapsed {s}s`.
- **Stopping:** `stop` on stdin finishes each thread's current game. Closing stdin doesn't stop it.
- **Determinism:** searches are node-limited, single-threaded and use a per-thread TT, so a settable seed would probably reproduce each thread's games. Threads share a game counter, though, so with a game limit the split across files is not deterministic.
- **Network:** embedded at build time from `EVALFILE`, or from the net named in `network.txt`, so plyforge's network make variable already works.
- **Pilot numbers:** about 3,580 positions/s on a 13900K with 32 threads; about 137 positions a game; 69% survive the default filter; about 4.3 bytes a position.

## 2. Formats

| Format | Layout | Bytes per position | Order |
|---|---|---|---|
| marlinformat [V] | `PackedBoard`: occupancy u64, 16 bytes of piece nibbles, stm/ep, halfmove, fullmove, i16 eval, wdl, extra | 32 | position |
| bulletformat [V] | `ChessBoard`, side-to-move relative, with no castling or halfmove | 32 | position |
| viriformat [V] | per game: a marlinformat header, then (u16 move, i16 white-relative score) per position, then a 4-byte zero terminator | about 4 | game |
| Stockfish binpack [V] | `BINP` blocks of chains: a 32-byte stem, then delta-encoded move and score | about 2 [I] | game |
| text [V] | `FEN \| white-relative cp \| 1.0/0.5/0.0` | about 70 [I] | position |

**Libraries that read viriformat** (checked 2026-12-23):
- PyPI has none under the names `viriformat`, `marlinformat` or `bulletformat`, and a search found no other Python reader.
- The format author's Rust crate, [`viriformat`](https://docs.rs/crate/viriformat/3.0.0) 3.0.0, reads it but doesn't suit checking uploads [V]. It checks a game's header only in debug builds, panics on an unknown piece or result when unpacking one, and gives the same end-of-file error for an empty, torn or unterminated stream.

So the instance has its own reader, `plyforge.viriformat`.

**What bullet reads [V]:**
- Trainer loaders: `SfBinpackLoader`, `ViriBinpackLoader`, `MontyBinpackLoader`, `DirectSequentialDataLoader` (bulletformat), and text in memory.
- `bullet-utils`: `convert` (marlinformat, cudadformat, text or ataxx into bulletformat), `interleave`, `shuffle`, `validate`, plus `viribinpack` subcommands (count, head, interleave, splat).
- The binpack loaders take several files and shuffle through an in-memory buffer, and require a filter function.
- Docs: [bullet docs/3-data.md](https://github.com/jw1912/bullet/blob/main/docs/3-data.md).

**Combining files from many machines:**
- marlinformat, bulletformat and viriformat records or games are self-contained with no file header, so files concatenate [I, from the layouts].
- bulletformat has to be shuffled before training, because `DirectSequentialDataLoader` reads it in order [V].
- Shuffling matters: Viridithas's network history records viri51 at −68 Elo, "whoops! forgot to shuffle" [V].

**Sizes [I]:** 1B positions is about 4 GB in viriformat, 32 GB in bulletformat or marlinformat, and 2 GB in binpack.

## 3. OpenBench and montytest

### OpenBench `DATAGEN` workload [V]

How it works:
- **Settings:** a Dev and a Base engine with their time controls (usually `tc=inf nodes=N`), `max_games`, `genfens_args`, and `play_reverses`, off by default. Turning reverses off assumes fixed-node play is deterministic.
- **Seeds:** the server advances `book_index` per workload under `select_for_update` and sends one random 31-bit `genfens_seed` per worker thread. The wiki describes a different seed layout (workload ID in the upper 32 bits, book offset in the lower 32), so the docs and code disagree.
- **Openings:** the worker runs `./engine "genfens N seed S book <None|Books/x.epd> <extra>" "quit"` and collects the `info string genfens <fen>` lines, giving up after 15 s with no new line. fastchess then plays `-openings … order=sequential start=N`, one game per opening.
- **Output:**
  - PGN with each move's comment cut down to `score/depth`, bz2-compressed and uploaded to `clientSubmitPGN`.
  - Stored as `<test>.<result>.<book_index>.pgn.bz2`, and converted offline, for example with [pgn2binpack](https://github.com/Disservin/pgn2binpack) (sfbinpack, or viriformat as experimental).
  - The workload always finishes as passing.

`gh search code "info string genfens"` finds about 60 engines, among them PlentyChess, Berserk, Clockwork, Lynx and Quanticade. PlentyChess's whole `datagen.cpp` is genfens.

Links: [wiki](https://github.com/AndyGrant/OpenBench/wiki/Data-Generation-Workloads), [genfens.py](https://github.com/AndyGrant/OpenBench/blob/master/Client/genfens.py).

### montytest [V]

montytest is a fishtest fork, and it has a `datagen` run type:
- The worker runs Monty's own binary: `<engine> -o data-<key>.binpack -n <nodes> -t <threads> -g <games> [-b book.epd]`.
- It parses W/L/D from stdout.
- It uploads `<run>-<task>.binpack.gz` to `/api/upload_vtd`.
- There is no fastchess.

Source: [worker/games.py](https://github.com/official-monty/montytest/blob/master/worker/games.py).

Fishtest itself has no datagen [I].

## 4. Scale

- **Positions per net [V]:** Viridithas's network history grows from 80M positions to 1.35B, then to "5b fens" and "8b fens" for later nets.
- **Node limits [V]:**

  | Engine | Soft nodes | Hard nodes |
  |---|---|---|
  | Viridithas | 25k | soft × 8 |
  | Stormphrax | 24k | 1M |
  | Avalanche | 10k | soft × 8 |
  | mudskipper | 10k | 80k |
  | Stockfish tools | `depth 3` by default | — |

- **Throughput [I]:** about 40–200 positions per second per thread, depending on node limit and engine speed. mudskipper measured about 110 on a 13900K.

## 5. Common practice

- **Openings [V]:**
  - 8 or 9 random plies in Viridithas, Stormphrax, PlentyChess and mudskipper.
  - Viridithas only takes random moves with SEE ≥ −1000.
  - Unbalanced openings are rejected after a check search, at |eval| above 1000 cp (Viridithas, mudskipper) or 500 cp (Stormphrax).
  - DFRC is a random index in 0..960². EPD books are optional, and Viridithas's history mentions UHO books.
- **Adjudication [V]:**
  - Viridithas: a win after 4 decisive plies, a draw after 12.
  - Stormphrax: 1250 cp for 5 plies; a draw within 10 cp for 10 plies after ply 70.
  - Stockfish: `eval_limit 3000`.
- **Filtering:** usually at conversion or training time [V]. Viridithas `splat` defaults to `min_ply 16`, `min_pieces 4`, tactical and in-check filtered. Stockfish filters during generation instead (`write_min_ply 16`).
- **Bootstrapping [V]:** Viridithas started from HCE-labelled lichess games, then repeated self-play, each net generating data for the next.
- **Seeds:** no common practice. Viridithas has none, Stormphrax's is random but logged, and Avalanche and Stockfish accept one.
