# How OpenBench scales for CPU speed and builds engines

Research for [prozn/plyforge#3](https://github.com/prozn/plyforge/issues/3). Compares OpenBench with Fishtest.

**Sources** (primary only, read but not run):

- OpenBench at [`8b53673`](https://github.com/AndyGrant/OpenBench/tree/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c). Links below shorten this to `OB:path#L`.
- Fishtest at [`ea59d0c`](https://github.com/official-stockfish/fishtest/tree/ea59d0c793613882480198bf5402401054046ad7). Links below shorten this to `FT:path#L`.

Each link points to that exact commit.

## Answer in brief

- **OpenBench scaling.** Each engine has an admin-set reference speed, `EngineConfig.nps`. It is copied into each test as `scale_nps`. The test also gets a `scale_method` of `DEV`, `BASE` or `BOTH`. Before playing, the worker runs `<binary> bench` once per thread, all in parallel, and averages the reported NPS. It then computes `factor = scale_nps / measured_nps`, or the average of the dev and base factors for `BOTH`. Base time and increment, or the movetime, are multiplied by `factor`. Fixed-nodes and fixed-depth controls are not scaled. The same benches also check the commit's bench signature.
- **Fishtest scaling.** There is one hardcoded constant: `factor = 672000 / base_nps`. Here `base_nps` is the mean per-thread NPS from parallel depth-13 benches of the *base* engine, after a depth-11 warm-up. Workers below a threshold that depends on concurrency are refused.
- **OpenBench builds.** The worker does not run `git clone`. It downloads GitHub's `zipball/<sha>` archive, which the server resolved through the GitHub API when the test was created. It then runs `make -j EXE=<name> [CC=|CXX=<compiler>] [EVALFILE=<abs net path>]` in the engine's configured build `path`. Binaries are cached in `Engines/<engine>-<SHA8>[-<net8>]`. Networks are downloaded from the OpenBench server, checked against the first 8 hex digits of their SHA-256, and cached under `Networks/`. Each engine's config lists acceptable compilers with optional minimum versions (`"clang++>=15"`), required CPU flags and supported OSes. The server only gives a worker tests for engines it can build.
- **Fishtest builds.** It only builds Stockfish. It also downloads `zipball/<sha>`, caching it in an optional global cache. It runs `make -j<concurrency> profile-build ARCH=<native or detected> COMP=gcc|mingw|clang` and then `make strip`, with `CXXFLAGS=-DNNUE_EMBEDDING_OFF`. Networks named in `evaluate.h` are fetched from the Fishtest server. They are checked against the 12-hex SHA-256 prefix in the filename and passed to fastchess as `EvalFile` options.
- **Toolchain.** An OpenBench worker needs `make`, plus `g++` or `clang++` to build fastchess and detect the ISA. It also needs whatever compilers each engine config asks for, such as cargo or rustc for Rust engines. A Fishtest worker needs `make`, `strip`, and g++ ≥ 10.2 or clang++ ≥ 11.0, with `llvm-profdata` for clang PGO.

## 1. OpenBench: time-control scaling

### Where the reference NPS comes from

- `EngineConfig` stores one `nps` integer per engine, set by an admin ([OB:OpenBench/models.py#L54-L60](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L54-L60)). The older `Engines/<name>.json` files had to contain a positive integer `"nps"` ([OB:OpenBench/management/commands/import_engines.py#L63-L64](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/management/commands/import_engines.py#L63-L64)).
- When a user picks the dev engine, the create-test form pre-fills `scale_nps` from that engine's `nps`. It sets `scale_method` to `DEV` for tunes and `BASE` otherwise ([OB:OpenBench/static/create_workload.js#L235-L236](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/static/create_workload.js#L235-L236)). Both are stored on the `Test`, and `BASE` is the model default ([OB:OpenBench/models.py#L188-L191](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L188-L191), [#L226-L227](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L226-L227)). `scale_nps` must be a positive integer ([OB:OpenBench/workloads/verify_workload.py#L111-L113](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py#L111-L113)).
- So the reference is **per test, defaulted per engine**, and the user can edit it. It is sent to the worker as `workload.test.scale_nps` / `scale_method` ([OB:OpenBench/workloads/get_workload.py#L240-L241](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L240-L241)).

### How the worker measures its NPS

- The order is: build or download both engines, then measure, then play ([OB:Client/worker.py#L1123-L1145](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1123-L1145)).
- `safe_run_benchmarks` calls `bench.run_benchmark(binary, config.threads, sets=1, expected=<commit bench>)` ([OB:Client/worker.py#L1262-L1279](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1262-L1279)). `config.threads` is the worker's `--threads`, the total game concurrency.
- `run_benchmark` starts `threads` processes at once, each running `./<binary> bench`. Each has a 60 s timeout. It parses `nodes` and `nps` from stdout with loose regexes that cover the Ethereal and Stockfish output formats. It rejects the run if any value fails to parse, if the node counts differ (non-deterministic), or if the node count is not the expected bench. It returns the **arithmetic mean NPS** across the processes ([OB:Client/bench.py#L42-L124](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/bench.py#L42-L124)). There is no warm-up run.
- Every bench therefore does two jobs: it checks the signature and it measures speed. Engines must accept a bare `bench` argument and print node and NPS totals.

### Scaling formula

From [OB:Client/worker.py#L918-L946](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L918-L946):

```
DEV  : factor = scale_nps / dev_nps
BASE : factor = scale_nps / base_nps
BOTH : factor = (scale_nps/dev_nps + scale_nps/base_nps) / 2
```

The same factor applies to **both** engines' time controls ([OB:Client/worker.py#L510-L519](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L510-L519)). `scale_time_control` handles each format as follows ([OB:Client/worker.py#L859-L898](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L859-L898)):

- `N=<nodes>` or `D=<depth>`: not scaled, sent as `tc=inf nodes=…` or `depth=…`.
- `MT=<ms>`: `st = ms * factor / 1000`, with `timemargin=250`.
- `[moves/]base[+inc]`: base and increment are each multiplied by `factor`, with `timemargin=250`.

There is no lower bound on worker speed. A slow worker just gets a longer clock. The `--noisy` flag lets a worker opt out of every time-based test ([OB:OpenBench/workloads/get_workload.py#L119-L121](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L115-L117)).

### Telemetry

- The worker reports `dev_nps`, `base_nps` and their mean to `clientSubmitNPS`. The server stores them on the `Machine` in MNPS ([OB:Client/worker.py#L294-L299](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L294-L299), [OB:OpenBench/views.py#L838-L844](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L838-L844)).
- After a workload, the worker parses per-move `<time>s, n=<nodes>` comments from the PGNs. It reports raw time and time divided by `factor` for each side ([OB:Client/pgn_util.py#L151-L175](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/pgn_util.py#L151-L175)). The test page groups these by user, CPU, ISA and microarchitecture ([OB:OpenBench/workloads/view_workload.py#L122-L187](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/view_workload.py#L122-L187)). This makes it possible to see how well the bench-based scaling matches in-game speed.

## 2. OpenBench: building engines

### Server-side build description

- Each `EngineConfig` has a `source` repo, a `private` flag and four space-separated build fields:
  - `build_path`: the Makefile directory inside the repo.
  - `build_compilers`: acceptable compilers, each optionally with `>=x.y.z`.
  - `build_cpuflags`: required CPU flags.
  - `build_systems`: allowed `platform.system()` values.

  These are exposed as `build()` ([OB:OpenBench/models.py#L54-L81](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L54-L82)).
- `clientGetBuildInfo` returns `{engine: {path, compilers, cpuflags, systems, private}}` for every engine ([OB:OpenBench/views.py#L737-L745](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L737-L745)).
- At test creation the server resolves the branch, tag or SHA through the GitHub API, using a token for private engines. It reads the bench from the commit message unless one was given. It stores `source = https://api.github.com/repos/<o>/<r>/zipball/<sha>` ([OB:OpenBench/workloads/verify_workload.py#L403-L465](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py#L403-L465)). Only GitHub is supported, and private engines cannot use forks.

### Capability matching

- On startup the worker probes each engine's compiler list in order. It runs `<compiler> --version` (falling back to `version`, `-v`, `-version`) and keeps the first compiler that meets the version requirement. It also checks for `credentials.<engine>` token files on private engines, reads CPU flags through py-cpuinfo, detects the ISA by asking `g++`/`clang++ -march=native` for macros, and detects the microarchitecture ([OB:Client/worker.py#L169-L252](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L169-L252), [OB:Client/worker.py#L1026-L1089](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1026-L1089)).
- The server then computes `machine.info['supported']`. It requires all the engine's CPU flags. It requires a token for private engines and a compiler for public ones. It requires the OS to be in `systems` ([OB:OpenBench/views.py#L772-L795](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L772-L795)). Workload selection keeps only tests whose dev **and** base engines are in `supported`. It can also filter on per-test regexes over the ISA and microarchitecture ([OB:OpenBench/workloads/get_workload.py#L95-L187](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L91-L186)).
- The server hashes every engine's build settings into a checksum. Editing `nps` or presets does not change it ([OB:OpenBench/models.py#L108-L121](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L108-L124)). If a worker's recorded checksum no longer matches, the server tells it to soft-restart and re-probe ([OB:OpenBench/views.py#L704-L706](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L704-L706)).

### Build steps

`prepare_engine` ([OB:Client/utils.py#L274-L328](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/utils.py#L274-L328)):

1. **Cache check.** Return early if `Engines/<engine>-<SHA8 upper>[-<last 8 of net sha>]` already exists, with a `.exe` suffix on Windows ([OB:Client/utils.py#L155-L177](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/utils.py#L155-L177)). Binaries are keyed by commit plus network, not by compiler or flags.
2. **Download.** Fetch the zipball with `requests.get`, adding `Authorization: token …` for private engines ([OB:Client/utils.py#L147-L152](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/utils.py#L147-L152)). Unzip it into a temporary directory. There is no git and no source cache.
3. **Make.** `makefile_command` builds the command ([OB:Client/utils.py#L179-L193](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/utils.py#L179-L193)):
   ```
   make -j EXE=<binary name>
        [CXX=<compiler> if '++' in compiler, else CC=<compiler>]   # omitted for rustc/cargo
        [EVALFILE=<absolute path to network>]
   ```
   It runs with `cwd = <src root>/<build.path>`. If make fails or no binary appears, the output is sent to the server (`clientSubmitError`) and the test is blacklisted locally ([OB:Client/worker.py#L1212-L1240](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1212-L1240)).
4. **Move.** Move `<build.path>/<EXE>` into `Engines/`.

The **makefile contract** for an engine is: accept `EXE=` for the output filename and `EVALFILE=` for an embedded network. Also accept `CC=`/`CXX=` for the compiler, unless the compiler is rustc or cargo, where nothing is passed. OpenBench sets no `ARCH`, no PGO target, and no stripping. Each engine's Makefile decides those, usually with `-march=native`. The Docker image sets `RUSTFLAGS="-C target-cpu=native"` and installs `cargo-pgo` ([OB:Docker/Dockerfile](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Docker/Dockerfile)).

### Networks

- The workload names a network by SHA. The worker fetches `api/networks/<engine>/<sha>[/compressed]` from the **OpenBench server** with the user's credentials. It decompresses zstd if the server sent `.zst`, and writes the file to `Networks/<sha>`. It checks that the first 8 hex digits of its SHA-256 match, and deletes the file if they don't ([OB:Client/utils.py#L240-L272](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/utils.py#L240-L272), [OB:Client/worker.py#L1193-L1210](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1193-L1210)).
- The network is embedded at build time through `EVALFILE`. It is not passed as a UCI option.

### Match runner

- The worker builds OpenBench's fastchess fork from the repo and ref the server gives it, unless an existing `fastchess-ob` binary meets `fastchess_min_version`. The build runs `make -j CXX=<g++|clang++>` ([OB:Client/worker.py#L951-L1024](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L951-L1024), [OB:Config/config.json](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Config/config.json)).

### Toolchain a worker needs

- `make` and either `g++` or `clang++`. The worker exits without them ([OB:Client/worker.py#L125-L139](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L125-L139)).
- Python packages `requests`, `psutil`, `py-cpuinfo`, and optionally `zstandard` ([OB:Client/requirements.txt](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/requirements.txt)).
- Any compilers the engine configs list. The reference Docker image installs build-essential, clang/LLVM/lld, a rustup toolchain with `cargo-pgo` and `llvm-tools`, and even the .NET 10 SDK ([OB:Docker/Dockerfile](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Docker/Dockerfile)). That shows how varied a multi-engine instance's toolchains get.

### Observation

`safe_download_engine` always reads `config.compilers[engine][0]` ([OB:Client/worker.py#L1226](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1226)). The server, though, accepts a private engine on token presence alone, without checking for a compiler. A private engine with no compiler found locally would therefore appear to hit a `KeyError`. This is inferred from reading the code; it was not run.

## 3. Fishtest: scaling

- **Measurement.** `get_bench_nps` runs `games_concurrency` parallel `stockfish bench <hash> <threads> <depth> default depth`. It does a warm-up at depth 11, then measures at depth 13. Per-process NPS is `1000 * nodes / time_ms / threads`, and the result is the mean ([FT:worker/games.py#L458-L555](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L458-L555)). The signature is checked separately with a single-threaded depth-13 bench ([FT:worker/games.py#L558-L568](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L558-L568)).
- **Formula.** `factor = 672000 / base_nps`, using only the base engine's NPS. The new engine is benched but its result is thrown away. The minimum speed is `190000 / (1 + 3*tanh((concurrency-1)/8))` nps per thread. Slower workers get a `FatalException`. The code comment says the constants were recalibrated from SF11's 1.6M/0.7M to SF19 values using clang++ 22.1.8 on a Ryzen 7 PRO 7840U and a Xeon E5-2680 v3 (fishtest PR #2459) ([FT:worker/games.py#L1625-L1675](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1626-L1675)). The same 672000 constant is used on the server to estimate games per minute ([FT:server/fishtest/rundb.py#L212-L238](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L212-L238)).
- **TC rewrite.** `adjust_tc` parses the cutechess format `[moves/]base[:sec][+inc]`, multiplies base and increment by `factor`, and formats to 3 decimals. It also computes a watchdog `tc_limit` ([FT:worker/games.py#L995-L1025](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L995-L1025)). Unlike OpenBench, the margin is not fixed at 250 ms; `timemargin=10000` is added only when `nodestime` is used.

## 4. Fishtest: builds

- **Engine.** Stockfish only. The source is the run's `tests_repo` (any fork) at the resolved SHA, downloaded as `zipball/<sha>` through the GitHub API. It is cached as `<sha>.zip` in an optional `--global_cache` directory ([FT:worker/games.py#L841-L889](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L841-L889), [FT:worker/games.py#L1525](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1525)).
- **Networks.** The worker reads default net names from `evaluate.h`, or `ucioption.cpp` for older versions. It fetches them from `<fishtest>/api/nn/<net>` and validates `sha256[:12] == name[3:15]` ([FT:worker/games.py#L376-L455](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L376-L455)). Builds use `CXXFLAGS=-DNNUE_EMBEDDING_OFF` ([FT:worker/games.py#L813-L824](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L813-L824)). Networks are then passed to fastchess as `option.EvalFile*=<net>`, using names read from `stockfish uci` ([FT:worker/games.py#L348-L373](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L348-L373), [#L1609-L1616](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1609-L1616)).
- **Make.** The command is `make -j<concurrency> profile-build ARCH=<arch> COMP=<gcc|mingw|clang>`, using `build` on Apple Silicon, followed by `make strip`. The environment is restricted to `PATH`/`OS`/`TEMP` plus that `CXXFLAGS`. `ARCH` is `native` if `make help` lists it. Otherwise it is picked from `g++ -Q --help=target` or `clang++ -###` flags ([FT:worker/games.py#L692-L810](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L692-L810), [#L902-L965](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L902-L965)).
- **Binary cache.** Binaries are named `stockfish-<sha>-<compiler>_<version>-<env hash>`, so unlike OpenBench the key includes the compiler. A cached binary is health-checked with a quick bench before reuse ([FT:worker/games.py#L827-L867](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L827-L867)). Old binaries are trimmed, keeping 50 for up to 30 days, and networks likewise keeping 10 for 30 days ([FT:worker/games.py#L164-L180](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L164-L180)).
- **Toolchain.** The worker needs `make` and `strip` ([FT:worker/worker.py#L1124-L1150](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/worker.py#L1124-L1150)), and g++ ≥ 10.2 or clang++ ≥ 11.0 ([FT:worker/worker.py#L68-L73](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/worker.py#L68-L73)). The clang++ checks exclude clang masquerading as g++, and clang without `llvm-profdata` ([FT:docs/6-worker.md](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/docs/6-worker.md)). fastchess is pinned to one SHA and built with `make -j CXX=<compiler>` ([FT:worker/worker.py#L75](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/worker.py#L75), [#L426-L470](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/worker.py#L426-L470)).

## 5. Comparison

| | OpenBench | Fishtest |
|---|---|---|
| Reference NPS | Per engine (`EngineConfig.nps`), copied to and editable on each test | One constant, 672 000 nps/thread |
| Engine benched for scaling | DEV, BASE, or mean of the two factors (`scale_method`) | Base only |
| Bench run | `<bin> bench` × threads in parallel, once, no warm-up, mean NPS | Depth-11 warm-up, then depth-13 × concurrency, mean per-thread NPS |
| Scaled controls | base+inc, moves/base+inc, movetime; not nodes or depth | base+inc, moves/base+inc |
| Slow-worker floor | None (`--noisy` opts out of timed tests) | 190 000 / (1+3·tanh((c−1)/8)) nps |
| Source fetch | GitHub zipball, token for private repos, no cache | GitHub zipball, optional global zip cache |
| Build command | `make -j EXE= [CC=/CXX=] [EVALFILE=]` in a configured subdirectory | `make -jN profile-build ARCH= COMP=` then `make strip` |
| Network delivery | From the OB server, embedded with `EVALFILE`, 8-hex SHA prefix check | From the FT server, loaded at runtime as a UCI `EvalFile`, 12-hex SHA prefix check |
| Binary cache key | engine + commit SHA8 + net SHA8 | sha + compiler + version + env hash, health-checked |
| Worker eligibility | Server-side match on compilers, tokens, CPU flags, OS, ISA/uarch regex | Single engine; compiler version gate only |

## Implications for plyforge (not decisions)

- To support many engines, OpenBench's makefile contract (`EXE`, `EVALFILE`, `CC`/`CXX`) plus capability matching on the server is the proven approach. Fishtest's `ARCH`/`COMP`/`profile-build` flow only works for Stockfish.
- OpenBench's binary cache key ignores the compiler and toolchain. A worker whose compiler changes keeps using stale binaries. Fishtest's key avoids this.
- OpenBench folds the signature check and the speed measurement into one bench with no warm-up. Fishtest separates them and warms up first. Fishtest's slow-worker floor protects test quality at very short time controls, and OpenBench has no equivalent.
