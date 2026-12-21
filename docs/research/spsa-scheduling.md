# How SPSA work is scheduled: Plyforge against Fishtest and OpenBench

This note checks three concerns about how Plyforge runs an SPSA test. Does it keep worker cores busy? Are its Perturbations stale? Is its SPSA bookkeeping correct? It compares Plyforge with Fishtest and OpenBench, lays out options and recommends one. It extends [`spsa.md`](spsa.md), which covers the algorithm itself. Sources are pinned to these commits (read 2026-12-21; no upstream code was run):

- Plyforge, this repository at `39dcb8e`. Link prefix below: **P** = the repository root, so P `server/src/plyforge/tuning.py` is [`../../server/src/plyforge/tuning.py`](../../server/src/plyforge/tuning.py).
- Fishtest `official-stockfish/fishtest` @ [`ea59d0c`](https://github.com/official-stockfish/fishtest/tree/ea59d0c793613882480198bf5402401054046ad7), the same commit as `spsa.md`. **F** = `https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/`
- OpenBench `AndyGrant/OpenBench` @ [`8b53673`](https://github.com/AndyGrant/OpenBench/tree/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c), the same commit as `spsa.md`. **O** = `https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/`
- fastchess `v1.8.3-alpha` @ [`d7b47e8`](https://github.com/Disservin/fastchess/tree/d7b47e8dec6b564aaf4cbb2922ab37e6c6761e75), the release Plyforge pins (see [`fastchess.md`](fastchess.md)). **FC** = `https://github.com/Disservin/fastchess/blob/d7b47e8dec6b564aaf4cbb2922ab37e6c6761e75/`

The idle-time figures in §4 come from a small Monte Carlo model of list scheduling, run for this note. The model is described there. Its numbers are estimates, not measurements.

## Answer in brief

1. **Core utilisation: confirmed.** The worker plays an SPSA Batch as one fastchess process per Perturbation, one after the other. It starts the next process only when the last one has exited (P `worker/src/plyforge_worker/worker.py` [L168-185](../../worker/src/plyforge_worker/worker.py#L168-L185)). By default a Perturbation is twice the Batch's slots in pairs, which is 4 games a slot (P `server/src/plyforge/tuning.py` [L141-143](../../server/src/plyforge/tuning.py#L141-L143)). So each run ends with a tail where slots finish one by one and stay idle until the slowest game ends. That happens once per Perturbation. At the default the model puts the loss at **about 12-19% of slot time on 8 slots and 9-14% on 4 slots**. The observed test set Pairs per Perturbation to 8 on 8 slots, which is only 2 games a slot per run: 17 runs in its 136-pair Batch and **about 20-31% of slot time lost** (§4.2). Fishtest runs about 16 games a slot per fastchess process at 8+0.08, so it loses about 3-6%. OpenBench SINGLE runs 32 games a slot per process, so it loses about 2-3%. At 2 games a slot the model puts the first idle slot at about 1.5 mean game lengths; the user saw it at about 28 s, which fits a mean game of about 19 s, and that agrees independently with the Batch size (§4.2).
2. **Stale Perturbations: confirmed, but the statistical cost looks small.** Every Perturbation of a Batch is drawn when the Batch is leased: from the same θ, at the same k (P `tuning.py` [L153-177](../../server/src/plyforge/tuning.py#L153-L177)). The j-th one is played and applied about j runs later. So it never sees its own Batch's earlier results, or any results from other workers after the lease. At 8+0.08 on 8 slots its θ is on average about 1.4 times as old as Fishtest's, and at worst about 2.5 times (§5). OpenBench SINGLE also keeps one Perturbation for a whole 32-game-a-slot workload. The delayed-gradient literature finds that bounded delays are asymptotically negligible when the gradient noise dominates, and SPSA on chess games is very noisy. A rough bound for this case puts θ's drift during a Perturbation's life at under about 0.14·c_k. Staleness is real, but the idle time is probably the larger cost.
3. **Statistical correctness: checks out.** The update rule, the k accounting, c_k and R_k, the integer floor and stochastic rounding, clipping, and the handling of partial, expired and duplicate reports all match the design and its upstream sources. I found no double-counting, no lost applied result and no wrong ordering. Four minor points (§6): θ can still move after a manual finish or cancel; a dropped partial Perturbation can bias results if failures depend on the parameters; clipping near a bound biases the step; and a Batch's later Perturbations use a slightly old k. Fishtest and OpenBench share the last three.
4. **Recommendation (§7.1), adopted in [ADR 0008](../adr/0008-spsa-plays-one-perturbation-per-game-slot.md).** Make each slot its own Lane, playing one Perturbation at a time as a one-slot fastchess run. Let each Lane lease its own Batch of about 15 minutes of whole Perturbations, so no Lane waits for another. Draw each Perturbation's values when its Lane is about to play it, not when the Batch is leased. Expected idle falls from 20-31% to the start-up cost of one fastchess run per Perturbation. Staleness ends up about equal to Fishtest's.

## 1. Terms

- **Slot**: one game at a time. A Batch's `concurrency` is its slots (P `server/src/plyforge/eligibility.py` [L242-248](../../server/src/plyforge/eligibility.py#L242-L248)).
- **Run**: one fastchess process.
- **g**: games a slot plays per run, on average. Plyforge's default is `2 · (2 · N) / N = 4`.
- **T_g**: the mean wall time of one game on the worker.
- **W**: workers on the test, assumed equally fast.

## 2. How Plyforge does it today

### 2.1 Batch sizing

- `offer_batch` sets a target of `slots · pairs_per_slot`. `pairs_per_slot` is the whole pairs one slot plays in `batch_minutes` at the worker's measured pace on the test. `batch_minutes` defaults to 15 (P `server/src/plyforge/workers.py` [L242-248](../../server/src/plyforge/workers.py#L242-L248), [L510-514](../../server/src/plyforge/workers.py#L510-L514); P `server/src/plyforge/models.py` [L101](../../server/src/plyforge/models.py#L101)).
- The pace is `(finished + concurrency) / (elapsed + nominal pair time)`. `elapsed` runs from lease to the latest report, so idle tails are already counted in it (P `server/src/plyforge/pace.py` [L34-64](../../server/src/plyforge/pace.py#L34-L64); [ADR 0004](../adr/0004-eta-follows-the-live-pool.md)). Idle time therefore shrinks later Batches. It does not make them overrun.
- The nominal pair time assumes 60 moves a side using the whole clock: at 8+0.08 that is `2 · 2 · (8 + 0.08 · 60) = 51.2 s` (P `server/src/plyforge/time_control.py` [L18](../../server/src/plyforge/time_control.py#L18), [L28-32](../../server/src/plyforge/time_control.py#L28-L32), [L54-67](../../server/src/plyforge/time_control.py#L54-L67)). Each worker plays the TC scaled by its NPS factor, so a fast machine plays a shorter clock (`GLOSSARY.md`, "NPS factor").
- For SPSA, the target is rounded down to whole Perturbations, with at least one: `max(1, target // size) · size` (P `tuning.py` [L146-150](../../server/src/plyforge/tuning.py#L146-L150)).
- `first_free_pairs` then takes the lowest unclaimed contiguous pairs, up to that limit. It stops at the next claimed range, at the test's end, and at the end of an expired Batch whose pairs are going out again (P `workers.py` [L387-414](../../server/src/plyforge/workers.py#L387-L414)). So a Batch can be shorter than the target, and its last Perturbation shorter than the rest.

**The 136-pair Batch.** The observed test is a 24,000-Iteration SPSA at 8+0.08 with Pairs per Perturbation set to 8, on a MacBook with 8 performance and 2 efficiency cores, playing on the 8 performance cores. So the Batch has 8 slots and is 17 Perturbations of 8 pairs: 2 games a slot per run, half the default. The target was 17 pairs a slot in 15 minutes, a measured pace of about 53 s a pair a slot, idle time included. On macOS the worker defaults to one slot per physical core of the fastest Core class (P `worker/src/plyforge_worker/cpus.py` [L477-479](../../worker/src/plyforge_worker/cpus.py#L477-L479); P `worker/src/plyforge_worker/cli.py` [L103-108](../../worker/src/plyforge_worker/cli.py#L103-L108)), so the efficiency cores are left idle on purpose and htop shows them idle all the time.

### 2.2 Perturbation generation

- `_lease` calls `tuning.issue` once, when the Batch is created (P `workers.py` [L532-540](../../server/src/plyforge/workers.py#L532-L540)).
- `issue` tiles the Batch's pairs with Perturbations of `pairs_per_perturbation or 2 · concurrency` pairs. It shortens the last one to fit. For each Perturbation it draws one sign and one rounding fraction per parameter. It computes both sides' option values from the **current θ at `k = iterations + 1`**, the same k for every Perturbation of the Batch (P `tuning.py` [L141-177](../../server/src/plyforge/tuning.py#L141-L177)).
- Signs and fractions come from `secrets.SystemRandom`, which is a fair ±1 and a uniform [0, 1) (P `server/src/plyforge/draws.py`). Spall's convergence conditions call for symmetric ±1 Bernoulli perturbations. [Spall 1998, *An Overview of the Simultaneous Perturbation Method*, JHU APL Tech. Digest 19(4)](https://www.jhuapl.edu/spsa/PDF-SPSA/Spall_An_Overview.PDF), p. 488-489.
- Each value is `θ ± c_k`. An integer parameter's two values are rounded as `floor(value + u)` with one shared `u`, then clipped (P `server/src/plyforge/spsa.py` [L176-202](../../server/src/plyforge/spsa.py#L176-L202)). An integer parameter's `c_k` is floored at 0.5 (P `spsa.py` [L139-144](../../server/src/plyforge/spsa.py#L139-L144)).
- The values are stored on the `perturbations` row before the worker sees them (P `models.py` [L1045-1070](../../server/src/plyforge/models.py#L1045-L1070)).

### 2.3 Worker execution

- `play_parts` loops over `tally.parts()`. For each Perturbation it awaits `run(part, pairs)`, which is a whole fastchess process. It then counts the part and wakes the reporter. If a part ended short, play stops (P `worker.py` [L168-185](../../worker/src/plyforge_worker/worker.py#L168-L185); P `worker/src/plyforge_worker/games.py` [L230-275](../../worker/src/plyforge_worker/games.py#L230-L275)).
- Each run is `-concurrency N -rounds pair_count -games 2 -repeat`, with that Perturbation's values as `option.<name>=` on each engine (P `games.py` [L351-354](../../worker/src/plyforge_worker/games.py#L351-L354), [L403-418](../../worker/src/plyforge_worker/games.py#L403-L418)).
- Inside one run, fastchess refills a slot as soon as its game ends. Each finished game calls `startNext()`, which queues the next pairing on the thread pool (FC [`app/src/matchmaking/tournament/base/tournament.cpp` L360-378](https://github.com/Disservin/fastchess/blob/d7b47e8dec6b564aaf4cbb2922ab37e6c6761e75/app/src/matchmaking/tournament/base/tournament.cpp#L360-L378); FC [`app/src/matchmaking/tournament/roundrobin/roundrobin.cpp` L55-77](https://github.com/Disservin/fastchess/blob/d7b47e8dec6b564aaf4cbb2922ab37e6c6761e75/app/src/matchmaking/tournament/roundrobin/roundrobin.cpp#L55-L77)). This agrees with the earlier empirical check. Two costs come at the end of a run:
  - The main thread checks for the last game once a second, so a run can outlive its last game by up to 1 s (FC `roundrobin.cpp` [L45-52](https://github.com/Disservin/fastchess/blob/d7b47e8dec6b564aaf4cbb2922ab37e6c6761e75/app/src/matchmaking/tournament/roundrobin/roundrobin.cpp#L45-L52)).
  - Engines are cached per run (FC `tournament.cpp` [L99-121](https://github.com/Disservin/fastchess/blob/d7b47e8dec6b564aaf4cbb2922ab37e6c6761e75/app/src/matchmaking/tournament/base/tournament.cpp#L99-L121)), so every new run starts its engines afresh. I did not measure what that costs.
- The worker benches both engines at full load once per Batch, not once per run (P `worker.py` [L497](../../worker/src/plyforge_worker/worker.py#L497)). That keeps the cores busy, so it is not idle time.

### 2.4 Reporting

- A reporter task runs alongside play. It reports every 30 s, and straight after each finished Perturbation (P `worker.py` [L53](../../worker/src/plyforge_worker/worker.py#L53), [L345-361](../../worker/src/plyforge_worker/worker.py#L345-L361)). Reporting never holds up fastchess: `report_now` only sets an event.
- Reports are cumulative. They list only whole Perturbations, each with its signs and results (P `games.py` [L244-275](../../worker/src/plyforge_worker/games.py#L244-L275)). A Perturbation left part-played is not reported, and its pairs go back to the test.

### 2.5 θ update and k accounting

- `record_report` locks the Batch and the test, then refuses a report whose lease has run out (P `workers.py` [L696-732](../../server/src/plyforge/workers.py#L696-L732)).
- `finished_perturbations` checks the report: every listed Perturbation must belong to the Batch, appear once, carry the signs it was issued with, have the right pair count and consistent game counts. An already-applied Perturbation must have the same results as before. The finished pairs must be exactly the union of the listed Perturbations, and the totals must be their sum. Newly finished Perturbations come back sorted by id (P `tuning.py` [L228-270](../../server/src/plyforge/tuning.py#L228-L270)).
- If the report finishes at least the pairs already known, `apply` runs (P `workers.py` [L1006-1013](../../server/src/plyforge/workers.py#L1006-L1013)). For each Perturbation, in issue order, it does the following (P `tuning.py` [L273-310](../../server/src/plyforge/tuning.py#L273-L310); maths in P `spsa.py` [L160-174](../../server/src/plyforge/spsa.py#L160-L174)):
  - sets `θ ← clip(θ + R_k · c_k · (W − L) · sign)` on the **current** θ, using the **stored** k and signs;
  - adds the Perturbation's pair count to `iterations`;
  - stamps the Perturbation `accepted_at`;
  - stores a θ sample.
- One Iteration is one game pair (`GLOSSARY.md`, "Iteration"). k for new Perturbations is `iterations + 1`, as in Fishtest, where `k = iter + 1` and `iter` grows by the pairs of each applied batch (F `server/fishtest/spsa_workflow.py` [L486-501](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_workflow.py#L486-L501); F `server/fishtest/spsa_handler.py` [L160-163](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_handler.py#L160-L163)).

## 3. Fishtest and OpenBench side by side

| | Plyforge | Fishtest | OpenBench SINGLE (default) | OpenBench MULTIPLE |
|---|---|---|---|---|
| Unit leased to a worker | Batch: about 15 min of pairs, with pair numbers | Task: about 30 min of games (`spsa.md` §2.1) | Workload | Workload |
| One fastchess run | one Perturbation: `2N` pairs, **4 games a slot** | one SPSA batch: `4 · max(1, round(tc_limit_ltc / tc_limit))` games a slot. SPSA doubles `tc_limit`, so at 8+0.08 that is round(300/80) = 4, **16 games a slot** (at 10+0.1, 12) | the whole workload: `-rounds 2·pairs_per·N -games 2`, **32 games a slot** with `pairs_per` = 8 | the whole workload, one runner per 2 slots: **16 games a slot** |
| Runs back to back? | yes, the next starts after the last exits | yes, plus a blocking `update_task` and `request_spsa` between runs | one run a workload, then a new workload request | all runners must finish before the next request |
| When a Perturbation is drawn | all of a Batch's, at lease | one, just before each run (`/api/request_spsa`) | one per workload, at assignment | one per runner, at assignment |
| Outstanding Perturbations per worker | the whole Batch's (9 or 17 here) | 1 (`task["spsa_params"]` is overwritten) | 1 | `N/2` |
| Who computes the step | server, from stored k and signs | server, from stored iter and flips, after a `sig` check | client, with frozen `r`, `c`, `flip` | client |
| When θ moves | after each whole Perturbation (reported at once) | once, at the end of each run | every 30 s, by the deltas of the pairs since the last report | every 30 s |
| Partial unit | dropped; its pairs go out again with fresh signs | not applied unless the SPSA game count equals `num_games`; the games still count in the stats | each pair's delta is applied as reported | same |
| Duplicate report | idempotent: an applied Perturbation must match and is not applied again | `spsa_params` is popped on first use; the game count must grow | **not idempotent**: a retried POST is applied again | same |

Sources for the table:

- **Fishtest worker.**
  - Batch size, SPSA TC doubling and the run loop: F `worker/games.py` [L1718-1724](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1718-L1724) and [L1840-1862](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1840-L1862).
  - `tc_limit = 3·base + 200·inc`, with the LTC reference 60+0.6: F `worker/games.py` [L995-1024](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L995-L1024) and [L1670-1671](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1670-L1671). For 8+0.08 that is `24 + 16 = 40`, doubled to 80. For 60+0.6 it is 300.
  - `-rounds games_to_play/2` and `-concurrency`: F `worker/games.py` [L1767-1777](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1767-L1777) and [L1811-1814](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1811-L1814).
  - `request_spsa` before each run, then a new `Popen`: F `worker/games.py` [L1345-1368](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1345-L1368) and [L1396-1452](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1396-L1452).
  - `update_task` once the batch is complete: F `worker/games.py` [L1286-1311](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1286-L1311).
- **Fishtest server.**
  - Draw, store and sign the flips: F `server/fishtest/spsa_handler.py` [L34-62](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_handler.py#L34-L62) and [L100-121](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_handler.py#L100-L121).
  - Pop, check `sig`, rebuild at the stored iter and apply: same file, [L127-173](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/spsa_handler.py#L127-L173).
  - Only a whole batch is applied: F `server/fishtest/rundb.py` [L1840-1841](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L1840-L1841).
  - The game count must grow: same file, [L1790-1800](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L1790-L1800).
  - A restart drops outstanding flips: same file, [L393-394](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L393-L394).
- **OpenBench server.**
  - Distribution: O `OpenBench/workloads/get_workload.py` [L323-353](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L323-L353).
  - Perturbations at assignment: O `OpenBench/spsa_utils.py` [L124-188](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/spsa_utils.py#L124-L188).
  - The server adds each delta with no deduplication: O `OpenBench/utils.py` [L546-613](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L546-L613).
- **OpenBench client.**
  - `-concurrency/-rounds/-games`: O `Client/worker.py` [L451-461](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L451-L461).
  - Runners start together, and the client waits for all of them: same file, [L1123-1190](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1123-L1190) and [L1428-1440](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1428-L1440).
  - A result is queued per finished pair: same file, [L1293-1343](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1293-L1343).
  - Delta with frozen `r`, `c`, `flip`: same file, [L341-387](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L341-L387).
  - 30 s reports; on an error the pending results are kept and sent again: same file, [L69](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L69) and [L713-744](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L713-L744).

All three systems keep fastchess busy within a run, and all three drain every slot at the end of a run. The difference is how many games a run holds. Fishtest scales its run length with the time control, aiming at a similar wall time between updates: "every 4 games at LTC, or a similar time interval at shorter TCs" (F `worker/games.py` [L1722-1724](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/worker/games.py#L1722-L1724)). OpenBench runs its whole workload in one process. Plyforge fixes a run at 4 games a slot whatever the time control, so at short time controls it drains 4 to 8 times as often as the others.

Freshness follows from the same choices:

- **Fishtest** draws each Perturbation at the last moment, from the latest θ.
- **OpenBench** draws once per workload. It feeds results back every 30 s, but they come from a Perturbation centred on the θ at assignment.
- **Plyforge** draws a whole Batch's worth up front.

## 4. Core utilisation

### 4.1 Model

- A run is `g · N` games on N slots, assigned greedily: a slot that frees up takes the next game, as fastchess does (§2.3).
- Game lengths are independent gamma draws with mean `T_g` and coefficient of variation (CV) 0.25, 0.4 or 0.6. At 8+0.08, short adjudicated games and long endgames make the CV hard to pin down, so the range is a guess. The two games of a pair share an opening, so their lengths are likely correlated. The model ignores that.
- Idle fraction = `1 − Σ game time / (N · run wall time)`, averaged over 4000 runs per cell.
- Not counted: fastchess's up-to-1 s exit poll, engine start-up per run, and anything between Batches.

| Slots N | Games a slot per run g | Idle, CV 0.25 | Idle, CV 0.4 | Idle, CV 0.6 | Run length / T_g | First idle slot / T_g |
|---|---|---|---|---|---|---|
| 8 | 1 | 27% | 37% | 47% | | |
| 8 | 2 | 20% | 25% | 31% | 2.7 | 1.5 |
| 8 | **4 (Plyforge default)** | **12%** | **15%** | **19%** | 4.7 | 3.5 |
| 8 | 8 | 6.5% | 8.0% | 10.7% | 8.7 | 7.5 |
| 8 | 16 (Fishtest at 8+0.08) | 3.4% | 4.2% | 5.7% | 16.7 | 15.5 |
| 8 | 32 (OpenBench SINGLE) | 1.7% | 2.1% | 2.9% | 32.7 | 31.5 |
| 8 | 34 (a 136-pair Batch played as one run) | 1.6% | 2.0% | 2.7% | | |
| 4 | **4 (Plyforge default)** | **9.4%** | **11.1%** | **13.5%** | 4.5 | 3.6 |
| 4 | 16 | 2.6% | 3.1% | 3.9% | | |
| 12 | 4 | 13.3% | 16.8% | 21.7% | | |
| 2 | 4 (one Lane of a split slot pool, §7) | 5.6% | 6.5% | 7.4% | | |
| 2 | 8 | 3.1% | 3.4% | 3.9% | | |
| 8 (OpenBench MULTIPLE: 4 runners of 2 slots, 32 games each, all must finish) | 16 | 6.0% | 8.6% | 11.8% | | |

### 4.2 The user's scenario

The observed test ran 8 slots with Pairs per Perturbation set to 8 (§2.1), so each run is 16 games on 8 slots: g = 2. Two independent readings agree on the game length:

- **From the first idle slot.** At g = 2 the first slot goes idle at about 1.5 T_g. The user saw that at about 28 s, so T_g ≈ 19 s.
- **From the Batch size.** The instance sized the Batch at 17 pairs a slot in 15 minutes, so it measured about 26.5 s a game a slot, idle time included (§2.1). If 20-31% of that is idle, a game itself takes about 18-21 s.

That is plausible at 8+0.08: a game using its whole clock takes 25.6 s, scaled by the worker's NPS factor, and engines rarely spend all of it. The other slots then drain for about 1.2 T_g (≈ 20 s) until the run's longest game ends, and only then does the next fastchess start. That matches "doesn't spool up until all cores are idle". It repeats 17 times a Batch, and about **20-31% of slot time is lost**, plus up to 1 s per run for fastchess's exit poll and the engines' start-up. At the default size of 16 pairs it would be 12-19%. Fishtest at the same time control loses about 3-6%, and OpenBench SINGLE about 2-3%.

Measured pace includes this idle time (§2.1). So the instance doesn't misjudge Batch lengths; each Batch just holds about a quarter fewer pairs than a fully busy worker would play.

A smaller Pairs per Perturbation gives SPSA more, noisier updates per game. Under today's scheduling it also costs CPU time directly, because every Perturbation ends in a drain. Each option in §7 that removes the drain also removes that link.

### 4.3 One Perturbation per slot

Here each slot plays whole Perturbations on its own, one game at a time: a one-slot fastchess run per Perturbation. A Batch holds x Perturbations a slot, so its Perturbation count is a multiple of the slot count. The model is the one in §4.1, with 8 slots, 8 pairs (16 games) per Perturbation and 20,000 Batches per cell. It is compared with a pair pool, where each free slot takes the Batch's next pair. In both columns, all the slots wait for the slowest before the next Batch starts.

| x | Games a slot per Batch | Whole Perturbations per slot: CV 0.25 / 0.4 / 0.6 | Pair pool: CV 0.25 / 0.4 / 0.6 |
|---|---|---|---|
| 1 | 16 | 8.2% / 12.6% / 17.9% | 5.9% / 6.8% / 8.3% |
| 2 | 32 | 6.0% / 9.3% / 13.3% | 3.0% / 3.5% / 4.4% |
| 3 (≈ 15 min at T_g ≈ 19 s) | 48 | 4.9% / 7.6% / 11.0% | 2.1% / 2.4% / 3.0% |
| 4 | 64 | 4.3% / 6.7% / 9.4% | 1.5% / 1.8% / 2.2% |
| 6 | 96 | 3.5% / 5.5% / 8.1% | 1.0% / 1.2% / 1.5% |

- **Why whole Perturbations lose more at the end of a Batch:** each slot's total time is a sum of about 48 games, and those totals differ by a few minutes from slot to slot. Slots that finish early wait for the slowest. A pair pool levels the slots to within about one pair.
- **The Perturbation count must be a multiple of the slots:** with 17 Perturbations on 8 slots, one slot plays the 17th while the other 7 wait for about 16 T_g, roughly 29% of a 15-minute Batch.
- **Assignment order hardly matters:** static and greedy assignment of whole Perturbations give the same figures to within 0.4 points.
- **Most of the loss goes once slots stop waiting for each other.** If each slot asks for its next Batch as soon as it finishes, neither column has an end-of-Batch wait. What remains is fastchess and engine start-up once per run: once per 16 games with whole Perturbations, once per 2 games in a pair pool. That cost is unmeasured (§8).

## 5. Staleness

### 5.1 How many updates land between a Perturbation's draw and its application

Here "updates" means applied Perturbations (Plyforge) or applied batches (Fishtest). "Pairs" means the pairs those updates cover; that is the better measure, because θ's drift grows with pairs applied, not with update count. Assume W equal workers with N = 8 slots at 8+0.08, and the run lengths from §4. Batch-start bench time is ignored; it would add to Plyforge's figures.

| | Age of θ when the result is applied | Updates landed in between | Pairs applied in between |
|---|---|---|---|
| Plyforge, j-th of P Perturbations (s = 16 pairs, run ≈ 4.7 T_g) | ≈ j · 4.7 T_g | own: j − 1; others: ≈ (W − 1) · j; total ≈ W·j − 1 | ≈ (W·j − 1) · 16 |
| Plyforge, mean over a 9-Perturbation Batch (j̄ = 5) | ≈ 23 T_g | ≈ 5W − 1 | ≈ (5W − 1) · 16; with W = 10: ≈ 780 |
| Plyforge, last of 9 | ≈ 42 T_g | ≈ 9W − 1 | ≈ (9W − 1) · 16; with W = 10: ≈ 1420 |
| Plyforge as observed: 8 slots, 17 Perturbations of 8 pairs (run ≈ 2.7 T_g), mean / last | ≈ 24 / 46 T_g | ≈ 9W − 1 / 17W − 1 | ≈ (9W − 1)·8 / (17W − 1)·8; with W = 10: ≈ 710 / 1350 |
| One Perturbation per slot (§7.1), drawn when the Lane starts it (run ≈ 16 T_g) | ≈ 16 T_g | ≈ 8W − 1 | ≈ (8W − 1) · 8; with W = 10: ≈ 630 |
| One Perturbation per slot, all x = 3 of a Lane's Batch drawn at lease, mean / last | ≈ 32 / 48 T_g | ≈ 16W − 1 / 24W − 1 | with W = 10: ≈ 1270 / 1900 |
| Fishtest (one Perturbation per 16-games-a-slot run = 64 pairs) | ≈ 16.7 T_g | ≈ W − 1 | ≈ (W − 1) · 64; with W = 10: ≈ 580 |
| OpenBench SINGLE (one per 32-games-a-slot workload) | 0 to 32.7 T_g, mean ≈ 16 T_g | own: one per 30 s report; others: theirs | ≈ W · N/2 pairs per T_g of age |

For one worker (W = 1), Fishtest's Perturbation sees no other updates. Plyforge's j-th Perturbation misses its own Batch's j − 1 earlier results. OpenBench's misses its own earlier 30 s reports. In pairs, Plyforge's mean delay is about 1.3-1.4 times Fishtest's, and its worst is about 2.5 times. The order of magnitude is the same, because Fishtest's single Perturbation covers a run four times as long. A Plyforge Perturbation drawn just before its own run would be about 4.7 T_g old: some 3.5 times fresher than Fishtest's.

The observed test's smaller Perturbations (8 pairs) barely change this. A Batch still covers about 15 minutes, so the pairs applied while a Perturbation waits are about the same (≈ 710 mean and ≈ 1350 worst with W = 10, against ≈ 780 and ≈ 1420 at the default). There are twice as many updates in that time, each half the size. θ's drift depends on the pairs, not the update count. Staleness is set by the Batch length; the Perturbation size hardly affects it.

The k is stale in the same way. Every Perturbation of a Batch uses `k = iterations + 1` from lease time. When the last one applies, `iterations` may have grown by the pairs above. Fishtest does the same within its batch. At the start of a run every worker's first Batch is issued at k = 1. Later in the run the effect fades, because c_k and a_k change slowly in k (γ = 0.101, α = 0.602).

### 5.2 What the literature says about delayed updates

- Agarwal and Duchi analyse stochastic gradient methods whose updates use delayed gradients. For smooth stochastic problems, "the delays are asymptotically negligible and we can achieve order-optimal convergence results" ([*Distributed Delayed Stochastic Optimization*, arXiv:1104.5525](https://arxiv.org/abs/1104.5525), NeurIPS 2011).
- Stich and Karimireddy give non-asymptotic rates for SGD with delayed updates on smooth quasi-convex and non-convex functions. The rate has "a stochastic term which is not affected by the delay" and "a higher order deterministic term which is only linearly slowed down by the delay". So "in the presence of noise, the effects of the delay become negligible after a few iterations" ([*The Error-Feedback Framework*, arXiv:1909.05350](https://arxiv.org/abs/1909.05350), JMLR 2020).
- Lian et al. prove an `O(1/√K)` ergodic rate for asynchronous parallel SGD on non-convex problems. Linear speedup "is achievable if the number of workers is bounded by √K" ([arXiv:1506.08272](https://arxiv.org/abs/1506.08272), NeurIPS 2015).
- Mishchenko et al. prove guarantees for asynchronous SGD that depend on the number of parallel devices rather than on the delays, using delay-adaptive step sizes ([*Asynchronous SGD Beats Minibatch SGD Under Arbitrary Delays*, arXiv:2206.07638](https://arxiv.org/abs/2206.07638), NeurIPS 2022).
- Spall states SPSA's convergence conditions for the synchronous algorithm. The gains `a_k`, `c_k` must go to zero "at rates neither too fast nor too slow", and the perturbations must be independent, symmetric and have finite inverse moments ([Spall 1998, Overview](https://www.jhuapl.edu/spsa/PDF-SPSA/Spall_An_Overview.PDF), p. 488). I found no SPSA-specific analysis of delays in these sources. That the SGD results carry over is my inference: SPSA's update is a noisy gradient step with an `O(c_k²)` bias, which is the setting those papers cover.

These results are for gradient noise that dominates the deterministic signal, and chess SPSA is deep in that regime. A pair's `W − L` is in [−2, 2] and is mostly noise, so the effect of delay should be small. One way to size it is to compare θ's random drift during a Perturbation's life with its own perturbation size `c_k`. Over D applied pairs, each parameter's drift has a standard deviation of about `R_k · c_k · √(D · σ²)`, where `σ² = E[(W − L)²]` per pair. That is `R_k · √(D · σ²)` in units of `c_k`.

With the defaults, `R_k / r_end = ((A + N)/(A + k))^α · (k/N)^{2γ}` peaks at about 1.8 near k ≈ 0.05·N. It is 0.41 at k = 1 and 1.0 at the end (computed for N = 100 000). Take an illustrative `r_end = 0.002` and `σ² ≈ 1`; the right values depend on the test.

- Plyforge's last Perturbation of a Batch, with W = 10 (D ≈ 1420): about 0.075 c_k at the end of the run, and 0.14 c_k at the peak.
- Fishtest (D ≈ 580): about 0.048 c_k and 0.087 c_k.

Both are small next to the ±c_k the Perturbation explores. Staleness grows with W and with Batch length. It matters most with many workers, large r_end, or a long `batch_minutes`.

## 6. Statistical correctness audit

| What was checked | Verdict | Evidence |
|---|---|---|
| Update rule `θ ← clip(θ + R_k·c_k·(W−L)·sign)` | **Correct**: it is `(a_k / c_k)·(W−L)·sign`, as in both upstreams (`spsa.md` §3) | P `spsa.py` [L160-174](../../server/src/plyforge/spsa.py#L160-L174) |
| `c_k = c / k^γ`, `R_k = a_k / c_k²`, `a_k = a / (A + k)^α`; A kept as a float | **Correct** | P `spsa.py` [L95-99](../../server/src/plyforge/spsa.py#L95-L99), [L139-144](../../server/src/plyforge/spsa.py#L139-L144) |
| Integer `c_k` floored at 0.5, with R from the floored c | **Correct** and matches OpenBench. The floor shrinks the step `a_k / c_k`, which errs on the safe side | P `spsa.py` [L23-25](../../server/src/plyforge/spsa.py#L23-L25), [L139-144](../../server/src/plyforge/spsa.py#L139-L144) |
| Stochastic rounding with one shared draw | **Correct**: `E[floor(x + u)] = x` for `u ~ U[0,1)`, so before clipping each side is unbiased and they are 2·c_k apart on average. With `c_k ≥ 0.5`, Dev and Base always differ by at least 1 | P `spsa.py` [L176-202](../../server/src/plyforge/spsa.py#L176-L202) |
| Signs: independent fair ±1 | **Correct** | P `server/src/plyforge/draws.py`; Spall 1998 Overview p. 488-489 |
| k accounting: `iterations` += pairs of each applied Perturbation; new ones are issued at `iterations + 1` | **Correct**, the same as Fishtest. All of a Batch's Perturbations share one k, which lags by the pairs in flight (§5.1). Early on, that makes steps smaller than the "true" k would give: at k = 1 against k ≈ 1400, about half the size. That is conservative, not harmful | P `tuning.py` [L153-177](../../server/src/plyforge/tuning.py#L153-L177), [L288-309](../../server/src/plyforge/tuning.py#L288-L309) |
| Stored k and signs used on apply, never the worker's | **Correct**; the signs a report sends are checked against the stored ones | P `tuning.py` [L254-255](../../server/src/plyforge/tuning.py#L254-L255), [L288-295](../../server/src/plyforge/tuning.py#L288-L295) |
| Double counting | **None found.** `accepted_at` guards each Perturbation. A re-sent report must match the stored results. Reports lock the Batch and the test row (`FOR UPDATE`), so two reports can't both apply one Perturbation, and offers can't re-lease pairs under a report | P `tuning.py` [L260-263](../../server/src/plyforge/tuning.py#L260-L263); P `workers.py` [L696-715](../../server/src/plyforge/workers.py#L696-L715) |
| Lost results | **No applied result is lost.** A report after the lease ran out is refused with 410 (P `workers.py` [L716-732](../../server/src/plyforge/workers.py#L716-L732)). So whole Perturbations finished but not yet reported are thrown away, and their pairs go out again with fresh signs. That wastes CPU but adds no bias, because the loss doesn't depend on the results. A report goes out within 30 s and right after each Perturbation, and the lease is 5 min, so only an outage of minutes loses work | P `workers.py` [L68](../../server/src/plyforge/workers.py#L68) |
| Ordering | **Fine.** Within a report, Perturbations apply in issue (id) order. Across workers they apply in arrival order, each on the then-current θ at its own k. That is standard asynchronous SPSA, as in Fishtest. Waiting to apply in global issue order would only add delay | P `tuning.py` [L270](../../server/src/plyforge/tuning.py#L270), [L288](../../server/src/plyforge/tuning.py#L288) |
| Pairs counted against Perturbations applied | **Consistent.** An SPSA report's finished pairs must be exactly its whole Perturbations, so reported pairs equal `iterations`. The test finishes when reported pairs reach the budget, and `first_free_pairs` never issues past it | P `tuning.py` [L264-269](../../server/src/plyforge/tuning.py#L264-L269); P `workers.py` [L661-680](../../server/src/plyforge/workers.py#L661-L680) |
| Partly played Perturbation | **Correct and unbiased in the usual case.** The worker never reports it, and the server refuses a report that would count it. Its pairs come back once the lease ends and go out with fresh signs, k and θ. After a short fastchess exit, the worker's final report renews the lease (P `workers.py` [L1016](../../server/src/plyforge/workers.py#L1016)), so the rest of the Batch's pairs wait up to 5 min before going out again. That costs order and time, not correctness. A GamesError ends the lease at once through `record_failure` | P `games.py` [L244-252](../../worker/src/plyforge_worker/games.py#L244-L252); P `workers.py` [L902-920](../../server/src/plyforge/workers.py#L902-L920) |
| Lease expiry and re-issue against pair ranges | **Correct.** An expired Batch's finished pairs, which are whole Perturbations, stay claimed. Its other pairs are reissued within that Batch's range only, re-tiled with the new Batch's size, the last one shortened | P `workers.py` [L387-414](../../server/src/plyforge/workers.py#L387-L414) |
| Older report arriving late | **Harmless**: it finishes a subset of the known pairs, so `new` is empty and nothing applies | P `workers.py` [L1008-1015](../../server/src/plyforge/workers.py#L1008-L1015) |

### Findings

1. **θ can move after a manual finish or cancel (minor; check the intent).** `record_report` applies Perturbations whatever the test's state. After a member finishes or cancels an SPSA test, a Batch still in play keeps its lease for its last report. That report then applies its finished Perturbations, and the worker is told to stop (P `workers.py` [L1006-1013](../../server/src/plyforge/workers.py#L1006-L1013), [L1038-1042](../../server/src/plyforge/workers.py#L1038-L1042)). Scenario: a member cancels at 14:00; a worker reports two more Perturbations at 14:00:20; θ, `iterations` and the samples change after the test shows as cancelled. This follows the documented rule that "a finished or cancelled test still stores its Batches' reports", but for SPSA it means the final θ isn't fixed at the moment of finishing. A test that ends at its Iteration budget is unaffected, because no Perturbation is in flight by then. OpenBench refuses reports once the test is finished (O `OpenBench/utils.py` [L563-564](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L563-L564)). Fishtest's `update_task` refuses inactive tasks (F `server/fishtest/rundb.py` [L1781-1788](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L1781-L1788)).
2. **Dropping partial Perturbations can bias results if failures depend on the parameters (risk; Fishtest shares it).** Only whole Perturbations count. Suppose a parameter value makes one side crash or lose on time often enough to cut fastchess short. Then Perturbations where that side holds the bad value are dropped more often than their mirror images, and the surviving results under-represent the failure. Fishtest drops partial batches the same way (F `rundb.py` [L1840-1841](https://github.com/official-stockfish/fishtest/blob/ea59d0c793613882480198bf5402401054046ad7/server/fishtest/rundb.py#L1840-L1841)). OpenBench counts every finished pair, so it is less exposed. This is rare in practice. Watching the failure rate by Perturbation sign would show whether it happens.
3. **Clipping near a bound biases the step (shared by all three).** When `θ ± c_k` is clipped, the two engines are less than 2·c_k apart. The update still assumes the full spread, and it can't reach past the bound. That is a known feature of projected SPSA and is the same upstream (`spsa.md` §1.1). The θ samples show it as a parameter pinned at its bound.
4. **A Batch's later Perturbations use an old k (negligible).** See the k row above and §5.1.

Nothing else looked wrong. Every protocol check in `finished_perturbations` has a test in P `server/tests/test_spsa_perturbations.py`: signs, ids, duplicates, partial play, expiry, late reports, restart and the exact budget.

## 7. Options and recommendation

This section was revised once the observed setup was known: 8 slots and 8 pairs per Perturbation (§2.1). An earlier draft preferred a pair pool (option H). §7.3 says why the recommendation changed.

### 7.1 Recommended: one Perturbation per slot, slots independent, Perturbations drawn when started

[#278](https://github.com/prozn/plyforge/issues/278) adopted this design and [ADR 0008](../adr/0008-spsa-plays-one-perturbation-per-game-slot.md) records it. The spec settled the details below: a Lane is one game's slots, so one slot for single-threaded engines; a worker plays its newest Batch on each Lane and one test at a time; SPRT, Fixed-games and Datagen Batches take one Lane covering every slot; and the automatic Pairs per Perturbation becomes a fixed 8.

1. **A slot plays one Perturbation at a time on its own.** Each slot is a [Lane](../../GLOSSARY.md), the set of a worker's slots that plays one Batch at a time: here a one-slot fastchess run (`-concurrency 1`), pinned to the slot's CPUs with `-use-affinity` ([ADR 0005](../adr/0005-fastchess-pins-games-on-every-architecture.md)), at the Perturbation's openings (P `games.py` [L383-398](../../worker/src/plyforge_worker/games.py#L383-L398)). When it ends, the Lane starts its next Perturbation. A worker with N slots has N Perturbations in play.
2. **Each Lane leases its own Batch.** The Batch is about `batch_minutes` of whole Perturbations for one slot. A Lane that finishes its Batch asks for the next at once, so no Lane waits for another. Today the instance counts only a worker's newest Batch (P `workers.py` [L417-431](../../server/src/plyforge/workers.py#L417-L431)), so this needs server work. Pace and Batch sizing are already per slot (§2.1).
3. **Each Perturbation is drawn when its Lane is about to play it.** The pair ranges are still tiled at lease. The signs, rounding draws, k and option values are drawn from the current θ when the Lane needs them: the first in the lease reply, each later one in the reply to the report that finishes the one before. The worker already reports straight after each Perturbation (§2.4), so this adds no requests.

**What to expect:**

- **Idle:** fastchess and engine start-up once per Perturbation, and no end-of-Batch wait. That is about 1-2% if start-up takes a few tenths of a second; it is unmeasured. Today the observed test loses 20-31%.
- **Staleness:** about Fishtest's (§5.1). A Perturbation lives about 16 T_g, the time one slot takes for 16 games.
- **Pairs per Perturbation:** it no longer affects idle time, only the tuning.

**Why step 3 belongs with steps 1 and 2.** A Lane's Perturbation takes about 16 T_g, against 2.7 T_g today. If a Lane's three Perturbations are all drawn at lease, the third is applied about 48 T_g after its draw. With W = 10 that is about 1,900 pairs, staler than today's worst (§5.1). Drawing on demand brings it to about 630.

**What it costs:**

- **The worker:** one Batch loop per slot instead of one per worker. Builds are shared between Lanes, and more PGN files and processes are in play.
- **Benching:** each Lane benches its engines at the start of its Batch. A Lane benches on one slot while the others play, so the machine is still at full load. The bench time per 15 minutes per slot stays about the same.
- **The instance:**
  - a worker holds one live Batch per slot;
  - thread accounting, scheduling and the workers page have to allow that;
  - about N times as many lease and report calls, one every few minutes per slot.
- **The protocol:** a lease reply carries one Perturbation's values, and a report reply carries the next. This needs a protocol version bump, coordinated between worker and server.

### 7.2 Every option

| Option | Verdict |
|---|---|
| **A. Bigger Perturbations by default** | Interim workaround only. Doubling g halves the idle time (§4.1), but it changes the tuning to cover a scheduling flaw |
| **B. Lanes of N/K slots, each taking the next Perturbation** | Adopted with K = N and independent Lanes (§7.1). With Lanes sharing Batches, the end-of-Batch wait stays at 5-11% (§4.3) |
| **C. Overlap runs by oversubscribing cores** | Rejected: engines slow down against their bench, so time controls stop being fair |
| **D. On-demand Perturbations** | Adopted as §7.1 step 3 |
| **E. Bounded outstanding Perturbations** | Covered by §7.1: a Lane holds one at a time |
| **F. Apply in issue order** | Rejected: no statistical gain (§5.2, §6), and early finishers would wait |
| **G. Shorter Batches for SPSA** | Not needed: on-demand draws decouple staleness from Batch length, and shorter Batches add benches without touching the drain. It is a cheap stopgap for staleness only |
| **H. Pair pool: each free slot takes the next pair** | Not chosen. It is freshest and has the least end-of-Batch idle when slots share a Batch (§4.3). But it starts fastchess and the engines once per pair (unmeasured), and its worker is the most complex. Once Lanes are independent, its idle advantage is mostly gone |
| **I. One Batch per worker, fetched when the first slot runs dry** | Not chosen ([ADR 0008](../adr/0008-spsa-plays-one-perturbation-per-game-slot.md)). Alternative to §7.1 step 2. The worker holds two overlapping Batches instead of one per slot. It needs the same server change to allow more than one live Batch, with less symmetry |

### 7.3 Why the recommendation changed

The first draft compared these options against today's 4 games a slot per run, and it assumed Lanes share a Batch's end. Under that assumption, whole-Perturbation Lanes look poor: 17 Perturbations on 8 Lanes leave 7 Lanes waiting for the 17th. A pair pool looked better because it levels the slots to within one pair. Two changes undo that:

- a Batch sized as a multiple of the slots removes the 17th Perturbation;
- independent Lanes remove the end-of-Batch wait entirely.

What separates the designs then is start-up cost, which the per-slot design pays 8 times less often, and worker complexity, which also favours it. Freshness favours the pair pool, but §5.2 found staleness at this level to be minor.

### 7.4 What would settle convergence per CPU-hour

1. **Measure first.** On the MacBook, take each fastchess run's wall time and its summed game durations from the `game_started` and `game_finished` events. Also time fastchess and engine start-up. That pins down T_g, the CV and the start-up cost.
2. **Then a simulator.** Use a discrete-event simulation of W workers with N slots each, with game lengths from the measurements above. Feed in pair outcomes from a synthetic quadratic Elo surface over a few parameters, using a pentanomial model at the time control's draw rate. Run Plyforge's exact `spsa.Schedule` on top. Compare today's scheduling, §7.1 and the pair pool. Measure the Elo of the final θ, or the distance to the known optimum, against CPU-hours, over many seeds. Fishtest's Autoselect documentation links [vdbergh/spsa_simul](https://github.com/vdbergh/spsa_simul) as a simulation basis (`spsa.md` §1.4). I have not read it.
3. **Then a paired real run.** Take one engine with deliberately detuned parameters and a known-good reference. Run the same SPSA under both schedulers on equal halves of the pool. Then test each final θ against the reference with a fixed-games match.

## 8. Open questions

- What is the real spread of game lengths (the CV) at 8+0.08 on the worker after NPS scaling? §4's figures span CV 0.25-0.6.
- How long do fastchess start-up and the engines' start-up (network load, `isready`) take per run? §7.1 pays it once per Perturbation.
- ~~Do a worker's Lanes all play the same test?~~ Settled by #278: yes, a worker plays one test at a time ([ADR 0008](../adr/0008-spsa-plays-one-perturbation-per-game-slot.md)).
- ~~Should plain tests use Lanes too?~~ Settled by #278: they share the code path as one Lane covering every slot, with no one-slot Lanes.
- Should θ freeze when a member finishes or cancels an SPSA test (Finding 1)?
- What `r_end` and worker counts do Plyforge's users actually run? §5.2's drift estimate scales with `r_end · √(pairs applied meanwhile)`.
- Whether the 0.602 and 0.101 defaults come from Spall's 1998 IEEE TAES paper is still unverified (`spsa.md` §1.5). The PDF fetched for this note is a scan with no text layer, and it doesn't bear on scheduling.
