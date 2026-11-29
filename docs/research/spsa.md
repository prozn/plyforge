# How SPSA works in Fishtest and OpenBench

Research for [prozn/plyforge#5](https://github.com/prozn/plyforge/issues/5). Sources are pinned to these commits (cloned 2026-11-26; no code was run):

- Fishtest `official-stockfish/fishtest` @ [`ea59d0c`](https://github.com/official-stockfish/fishtest/tree/ea59d0c793613882480198bf5402401054046ad7). Link prefix below: **F** = `https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/`
- OpenBench `AndyGrant/OpenBench` @ [`8b53673`](https://github.com/AndyGrant/OpenBench/tree/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c). Link prefix below: **O** = `https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/`

## Answer in brief

- **Same algorithm in both.** Both run "classic" asynchronous SPSA. The user gives each parameter `start, min, max, c_end, r_end`, plus global `alpha` (default 0.602), `gamma` (default 0.101), an `A` ratio (default 0.1) and a run length. At step `k` the perturbation is `c_k = c / k^gamma` and the gain is `a_k = a / (A + k)^alpha`. The constants `c` and `a` are solved so that at the last iteration `c_k = c_end` and `a_k / c_k² = r_end`.
- **One perturbation, two engines.** For every parameter the server draws a random sign `flip ∈ {−1, +1}`. One engine plays with `θ + c_k·flip` and the other with `θ − c_k·flip`, both clipped to `[min, max]`. They play game pairs, and the score is `result = wins − losses` of the "+" engine.
- **The update rule.** `θ ← clip(θ + R_k · c_k · result · flip)`, where `R_k = a_k / c_k²`. A batch of N pairs gives one update with the summed result. The iteration counter advances by N pairs.
- **How work is split.** Fishtest draws one perturbation per **worker batch**. A batch is about 4 games per concurrency slot, scaled by TC, and the worker calls `/api/request_spsa` before every batch. OpenBench draws perturbations once per **workload assignment**: one set per machine (SINGLE) or one set per 2-game runner (MULTIPLE). The client computes the delta and sends it back.
- **History.** Fishtest keeps a downsampled `param_history` of about 100 samples of `{theta, R, c}` per parameter. Samples have **no iteration or time stamp**; the chart recovers the iteration from `c` and `gamma`. OpenBench stores **only the current value**; time series exist only if someone polls the API with `Scripts/spsa/track_spsa.py`.

## 1. The algorithm and its settings

### 1.1 Inputs

| Setting | Fishtest | OpenBench |
|---|---|---|
| Per-parameter line | `name,start,min,max,c_end,r_end` (6 fields) — F `server/fishtest/spsa_workflow.py` L371-435 | `name,int\|float,start,min,max,c_end,r_end` (7 fields; adds a type) — O `OpenBench/spsa_utils.py` L47-90 |
| alpha default | 0.602 — F `spsa_workflow.py` L12-18 | 0.602 — O `Templates/OpenBench/create_workload.html` L180 |
| gamma default | 0.101 — same | 0.101 — same file L183 |
| A | user enters a ratio (default 0.1); stored as `A = int(ratio · num_games / 2)` iterations — F `spsa_workflow.py` L343-366 | user enters `a_ratio` (default 0.1); used as `a_ratio · iterations` in formulas — O `spsa_utils.py` L72, L150 |
| Run length | `num_games`; `num_iter = num_games // 2` (one iteration = one game pair) — F `spsa_workflow.py` L365 | `iterations` (default 25000) × `pairs_per` (default 8); finishes at `games ≥ 2 · pairs_per · iterations` — O `create_workload.html` L189-192, O `OpenBench/utils.py` L613 |
| Bounds | `min`/`max`, enforced by clipping (`clip_spsa_param_value`) — F `spsa_workflow.py` L296-297 | `min_value`/`max_value`, clipped with `np.clip` and on update — O `spsa_utils.py` L171-172, O `utils.py` L607-609 |

Full permalinks:
- F [`spsa_workflow.py`](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py) (defaults [L12-18](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L12-L18), state [L335-368](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L335-L368), parse [L371-435](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L371-L435))
- O [`spsa_utils.py`](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/spsa_utils.py) (create [L47-90](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/spsa_utils.py#L47-L90)), O [`create_workload.html` L115-192](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Templates/OpenBench/create_workload.html#L115-L192)

### 1.2 Derived constants (computed once at creation)

Both systems compute the same constants (F `spsa_workflow.py` [L430-433](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L430-L433); O `spsa_utils.py` [L70-72](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/spsa_utils.py#L70-L72)):

```
c     = c_end · N^gamma                 # N = total iterations
a_end = r_end · c_end²
a     = a_end · (A + N)^alpha
θ     = start
```

### 1.3 Per-step schedule

With `k = iter + 1` (Fishtest) or `k = 1 + games / (2 · pairs_per)` (OpenBench):

```
c_k = c / k^gamma
R_k = a / (A + k)^alpha / c_k²          # = a_k / c_k²
```

- Fishtest: `build_spsa_worker_step`, F `spsa_workflow.py` [L486-501](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L486-L501).
- OpenBench: `spsa_workload_assignment_dict`, O `spsa_utils.py` [L147-154](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/spsa_utils.py#L147-L154). Integer parameters have their `c_k` floored at 0.5: `max(c/c_compression, 0.0 if float else 0.5)`.
- **The iteration unit differs.** A Fishtest iteration is **one game pair**. An OpenBench iteration is **`pairs_per` game pairs**: OpenBench works out `k` from the game count at assignment time, so its `iterations` is a nominal counter. It does not count how many perturbations were actually drawn.

### 1.4 Fishtest "Autoselect" (UI-only hyperparameter chooser)

The Fishtest create form has an *Autoselect* checkbox (F `server/fishtest/templates/tests_run.html.j2` [L478-532](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/templates/tests_run.html.j2#L478-L532), [L1150-1182](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/templates/tests_run.html.j2#L1150-L1182)). It rewrites the inputs in the browser:

- `c_end = (max − min) / 6` for every parameter.
- One shared `r_end` from a chi² 95% quantile, the target precision (0.5 Elo) and a "virtual" draw ratio. The draw ratio is estimated from the TC with a logistic fit for the `UHO_4060_v4.epd` book.
- `num_games` is set from an assumed quadratic Elo surface (2 Elo variation over each interval) × `lambda_ratio = 3`.
- **`A = 0`, `alpha = 0`, `gamma = 0`**, so the gain and the perturbation stay constant for the whole run.

Code: F `server/fishtest/static/js/spsa_new.js` [L55-93](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/static/js/spsa_new.js#L55-L93), [L154-166](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/static/js/spsa_new.js#L154-L166). The method is documented in [vdbergh/spsa_simul `doc/theoretical_basis.pdf`](https://github.com/vdbergh/spsa_simul/blob/master/doc/theoretical_basis.pdf), which the form links to. I did not read that PDF for this note.

### 1.5 Relation to Spall

Neither codebase cites Spall: a grep for "Spall" and "simultaneous perturbation" in both repos finds only the Fishtest tooltip text. The defaults alpha = 0.602, gamma = 0.101 and A ≈ 10% of the iteration budget are the practical values Spall recommends in *"Implementation of the Simultaneous Perturbation Algorithm for Stochastic Optimization"*, IEEE Trans. Aerospace and Electronic Systems 34(3), 1998. That attribution comes from background knowledge. I did not re-read the paper in this session, so treat it as unverified. The Fishtest/OpenBench variant departs from textbook SPSA in four ways:

- The noisy loss difference `y(θ+) − y(θ−)` is replaced by a head-to-head match result (`W − L` of θ+ against θ−).
- The step is written as `R·c·result·flip`, which equals `(a_k / c_k) · result · flip`. Spall's `1/(2c_k)` factor is absorbed into `a`.
- Updates are applied asynchronously from many workers, using perturbations drawn at older iterations.
- Each parameter's `a` is scaled by its own `c_end²`, through `r_end`.

## 2. How work is split across workers

### 2.1 Fishtest

1. **Task.** A task is sized like any other run, at about 30 minutes of games for the worker (`task_duration = 1800`). For non-SPRT runs it is rounded to an even number of games. See F `server/fishtest/rundb.py` [L112](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L112) and [L1374-1388](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L1374-L1388). SPSA runs are capped at `200000 / sqrt(n_params)` cores (F `rundb.py` [L1563-1570](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L1563-L1570)).
2. **Batches inside a task.** The worker plays the task in batches of `games_concurrency · 4 · max(1, round(tc_limit_ltc / tc_limit))` games. The code comment reads "every 4 games at LTC, or a similar time interval at shorter TCs", with LTC taken as 60+0.6. See F `worker/games.py` [L1718-1732](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1718-L1732) and [L1670](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1670).
3. **One perturbation per batch.** Before each batch the worker POSTs `/api/request_spsa` (F `worker/games.py` [L1345-1368](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1345-L1368)). The server (F `server/fishtest/spsa_handler.py` [L34-62](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_handler.py#L34-L62), [L100-121](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_handler.py#L100-L121)) does the following:
   - Draws `flip` per parameter.
   - Returns `w_params` (θ + c·flip, clipped) and `b_params` (θ − c·flip, clipped).
   - Saves only `{iter, packed_flips}` on the task, packed as a bitset, and returns `sig = crc32(packed_flips)`.
4. **Integer rounding happens on the worker.** Each value is rounded stochastically as `floor(value + U(0,1))`, independently for the two engines. Fishtest has no int/float type: every value sent to the engine is an integer. See F `worker/games.py` [L1374-1393](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1374-L1393).
5. fastchess plays the batch as game pairs: new engine with `w_params` against base engine with `b_params`. The worker reports the batch's W/L/D in `result["spsa"]` along with `sig` (F `worker/games.py` [L1265-1269](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1265-L1269), [L1286-1300](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1286-L1300)). The worker doubles `tc_limit` for SPSA (F `games.py` [L1718-1719](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1718-L1719)).

### 2.2 OpenBench

1. **Workload.** `workload_size = pairs_per` (O `OpenBench/workloads/create_workload.py` [L220](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py#L220)). Dev and base are the same engine build (L213-218).
2. **Distribution modes** (O `OpenBench/workloads/get_workload.py` [L335-353](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L335-L353)):
   - **SINGLE** (default): one match-runner per socket at full concurrency. All of a socket's games use one perturbation, and that perturbation is duplicated across sockets.
   - **MULTIPLE**: `(threads / engine_threads) / 2` runners, each at concurrency 2, so each runner plays one pair at a time. Every runner gets its **own** perturbation.
   - In both modes, `rounds-per-runner = 2 · pairs_per · (1 if MULTIPLE else max_concurrency)`.
3. **Perturbation built at assignment.** `spsa_workload_assignment_dict` (O `spsa_utils.py` [L124-188](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/spsa_utils.py#L124-L188)) does the following:
   - Computes `c_k` and `r_k` from the current `games`.
   - Draws a `flips` matrix of shape `(n_params, permutations)`.
   - Builds `dev = θ + flip·c` and `base = θ − flip·c`.
   - Rounds integer parameters stochastically **on the server**, sharing one random draw between dev and base, then clips.
   - Sends `dev`, `base`, `flip`, `c` and `r` per parameter.
   - The client sets the values as UCI options (O `Client/worker.py` [L529-532](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L529-L532)).
4. **Results come back per game pair.** Each runner pushes a result to the queue whenever a pentanomial pair completes (O `Client/worker.py` [L1324-1343](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1324-L1343)).
5. **Reporting modes** (O `Client/worker.py` [L678-731](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L678-L731), `REPORT_INTERVAL = 30` s at [L69](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L69)):
   - **BATCHED** (default): queued pairs are sent every 30 s.
   - **BULK**: heartbeats only, with a single report at the end of the workload.

## 3. How results update parameters

### Fishtest

When a worker sends `update_task`, the server forwards the SPSA block to `update_spsa_data`. It does this **only if the SPSA game count equals the batch's `num_games`**, so a partial batch still counts toward run stats but does not move θ (F `rundb.py` [L1840-1841](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L1840-L1841)). `update_spsa_data` (F `spsa_handler.py` [L127-173](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_handler.py#L127-L173)) then:

1. Pops `task["spsa_params"]`, so each batch can apply only once. It rejects the update if `sig` does not match the stored flips, which guards against crashes and worker bugs.
2. Rebuilds `c_k` and `R_k` **at the iteration stored when the perturbation was issued**, using the stored flips.
3. Computes `result = wins − losses` and `game_pairs = num_games // 2`, then `spsa.iter += game_pairs`.
4. Applies `θ ← clip(θ + R·c·result·flip)` for every parameter (F `spsa_workflow.py` [L504-525](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L504-L525)). The whole batch counts as one step scaled by the summed result. `game_pairs` is accepted and then discarded (`del game_pairs`).
5. Appends to history if a sample is due (§4).

All of this runs under a per-run lock (`active_run_lock`). On a server restart, outstanding `spsa_params` are dropped (F `rundb.py` [L393-394](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L393-L394)). `num_games` cannot be changed on a live SPSA run, because the hyperparameters depend on it (F `server/fishtest/views_run.py` [L234-240](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/views_run.py#L234-L240)).

### OpenBench

1. **The client computes the delta.** For each reported pair, `delta += r · c · (W − L) · flip[runner_idx]`, with `r` and `c` frozen at assignment. The deltas are summed over all pairs in the report and sent as `spsa_delta`, a JSON list in parameter-index order (O `Client/worker.py` [L369-384](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L369-L384)).
2. **The server adds and clips.** Inside a transaction holding a `select_for_update` lock on the Test row, the server sets `value = clip(value + delta)` for each parameter and bulk-saves. It also adds the games to the test totals and sets `finished` once `games ≥ 2·pairs_per·iterations` (O `OpenBench/utils.py` [L546-613](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L546-L613)).
3. **The server trusts the client.** It does not re-derive or check the delta; there is no equivalent of Fishtest's signature check.

## 4. What history is recorded (for a parameters-over-time chart)

### Fishtest: downsampled `param_history`

- **Sampling period.** `period = num_iter / samples`, where `samples` is 100 if `n_params < 100`, `10000 / n_params` if `n_params < 1000`, and 1 otherwise (F `spsa_workflow.py` [L300-307](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L300-L307)). A run therefore gets about 100 samples, or about 10 000 values in total.
- **When a sample is taken.** After an update, if `len(history) + 1 ≤ iter / period`, one sample is appended: a list with one `{theta, R, c}` entry per parameter. `R` and `c` are the values for the batch that was just applied (F `spsa_handler.py` [L65-86](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_handler.py#L65-L86)). Samples have **no iteration number, timestamp or game count**. Because at most one sample is appended per update, a large batch can lag the schedule.
- **Schema and storage.** The schema is in F `server/fishtest/schemas.py` [L795-825](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/schemas.py#L795-L825). The history lives inside the run document at `args.spsa.param_history` and is left out of the default projections because of its size (F `rundb.py` [L70](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L70), [L1013](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L1013)).
- **Chart.** `build_spsa_chart_payload` (F `spsa_workflow.py` [L93-275](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L93-L275), [L528-594](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L528-L594)) builds the series:
  - It starts with a row of `start` values at x = 0.
  - It **recovers each sample's iteration** as `(c_base / c_sample)^(1/gamma) − 1`, taking the median across parameters.
  - If that fails, it spaces the points evenly. This happens with `gamma = 0` (as Autoselect sets) or when the recovered iterations are non-monotonic.
  - It appends a live point from the current θ, then emits rows of `{iter_ratio, values[], c_values[]}`.
  - The page passes this payload as `spsa_data` (F `server/fishtest/views.py` [L3405](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/views.py#L3405)).
- **Current-state table.** `format_spsa_value` (F `spsa_workflow.py` [L438-483](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L438-L483)) shows name, θ, start, min, max, current c, c_end, current R and r_end.

### OpenBench: no server-side history

- **Only the current value is stored.** `SPSAParameter.value` is "the only field that changes" (O `OpenBench/models.py` [L380-416](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L380-L416)). Past values are overwritten.
- **API.** `/api/spsa/<id>/{inputs,outputs,digest,perturbation}/` returns the original input, the current values, a CSV digest of current c and R, and a sample perturbation (O `OpenBench/views.py` [L1090-1112](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L1090-L1112); digest at O `spsa_utils.py` [L92-122](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/spsa_utils.py#L92-L122)).
- **History is client-side only.** `Scripts/spsa/track_spsa.py` polls `info` and `digest` every N minutes (default 2) and appends timestamped JSON lines to a local `spsa.<id>.log` (O [`Scripts/spsa/track_spsa.py` L36-75](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Scripts/spsa/track_spsa.py#L36-L75)).

## 5. Observations relevant to plyforge

These are inferences drawn from the code above, not claims made by the upstream projects.

1. **Stamp history samples.** Store an explicit iteration (and ideally the game count and time) on every sample. Fishtest has to reverse-engineer the x-axis from `c` and `gamma`, and that breaks for constant-gain runs.
2. **Keep perturbation state on the server, not the gain.** Fishtest re-derives `c` and `R` on the server from the stored `(iter, flips)` and checks a signature. OpenBench trusts a delta computed by the client. The Fishtest approach is the safer one when workers are not trusted.
3. **Perturbation granularity is a real design knob.** It ranges from per batch (Fishtest), to per machine (OpenBench SINGLE), to per 2-game runner (OpenBench MULTIPLE). Finer granularity explores more perturbations, but each update is noisier and staler.
4. **Units differ.** A Fishtest iteration is one game pair. An OpenBench iteration is `pairs_per` pairs, and its `A` is a ratio of iterations, not of games. Pick one definition and write it into `GLOSSARY.md`.
5. **Integer rounding differs.** Fishtest rounds each engine's value independently, on the worker. OpenBench rounds on the server with a shared random draw and floors `c` at 0.5 for integer parameters.
6. **OpenBench validation bug.** `verify_workload.py` checks `spsa_alpha` twice under the label "SPSA A-Ratio", so the A-ratio field itself is never validated (O `OpenBench/workloads/verify_workload.py` [L169-176](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py#L169-L176)).
