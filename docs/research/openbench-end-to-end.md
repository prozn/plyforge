# How OpenBench works end to end

Research for [prozn/plyforge#2](https://github.com/prozn/plyforge/issues/2).

**Source:** [AndyGrant/OpenBench](https://github.com/AndyGrant/OpenBench) at commit
[`8b53673`](https://github.com/AndyGrant/OpenBench/tree/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c)
(master, 2026-11-17). I read the source and did not run it. Every code link below is a
permalink to that commit.

## Summary

- **Stack:** a single Django app with server-rendered templates and SQLite by default
  ([settings.py#L90-L95](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenSite/settings.py#L90-L95)). Workers run a Python client
  that downloads its own code from GitHub and builds fastchess and the engines locally.
  A background thread in the web process packs uploaded PGNs into tar files.
- **Life of a test:** a user submits a form. The server resolves the branches through
  the GitHub API, gets the bench from the commit message, and creates a `Test` row that
  waits for approval. Approval makes it active. Workers poll `clientGetWorkload`. For
  each poll the server picks one test using priority first and then throughput-weighted
  fairness, and hands the worker a fixed-size **batch** of game pairs. The worker builds
  both engines, checks their benches, scales the time control by its measured NPS, runs
  fastchess, and posts cumulative trinomial and pentanomial counts every 30 s. Each
  result post recomputes the SPRT LLR under a row lock and can mark the test finished.
  The worker learns about it from the `stop` key in the next response.
- **There is no game reservation or lease.** A batch is not recorded anywhere except
  as a jump in `book_index` and the machine's current `workload` id. If a worker dies,
  its unplayed games are simply never played. Tests can overshoot `max_games` or the
  SPRT bound, because every worker on the test finishes and reports its in-flight pairs.
- **Approval** is two booleans on `Profile` (`enabled`, `approver`) plus one config
  flag (`use_cross_approval`). Approvers' own tests are approved automatically unless
  cross approval is on. Authors can stop, restart, delete and re-prioritise their own
  tests at any time, and none of that needs approval again.
- **Main pain points for Plyforge:** an ad hoc form-encoded protocol with no
  idempotency; per-session `Machine` rows and a shared secret; configuration split
  between a JSON file, database rows and credential files on disk; the server must be
  able to reach GitHub (repos must be on github.com); no live UI and no charts; status
  kept as a set of booleans rather than a state machine; and one `Test` table for four
  kinds of workload.

## 1. Data model

All models live in [`OpenBench/models.py`](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py).

| Model | What it holds | Notes |
|---|---|---|
| `Engine` ([L33-L41](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L33-L41)) | One build target: `name` (the branch as typed), `source` (GitHub zipball URL), `sha`, `bench` | Not deduplicated. Every test creates two new rows ([create_workload.py#L143](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py#L143), [#L150](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py#L150)). |
| `EngineConfig` ([L54-L92](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L54-L92)) | One engine *family* (e.g. "Ethereal"): repo `source`, `private`, default `nps`, build settings (`path`, `compilers`, `cpuflags`, `systems` stored as space-separated strings) and a `presets` JSON blob | Tests refer to it **by name**, and the name never changes ([L56](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L56)). Saving it bumps `ServerState.build_checksum`, which makes every worker re-register ([L83-L92](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L83-L92), [L107-L121](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L107-L121)). |
| `Book` ([L43-L52](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L43-L52)) | Opening book: `name`, `source` (zip URL), `sha` (sha256), `enabled` | Tests refer to it by name. |
| `ServerState` ([L94-L121](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L94-L121)) | A single row holding `build_checksum` | Used to tell workers that build settings changed. |
| `Profile` ([L123-L136](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L123-L136)) | Extends Django `User`: `enabled`, `approver`, `superuser`, game and test counters, a `repos` dict per engine, a default `engine` | These flags are the whole role model. |
| `Machine` ([L138-L150](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L138-L150)) | One **worker session**: owner `user`, `secret`, an `info` JSON blob (hardware, flags, supported engines, focus/only…), current `workload` id, latest `mnps`, `updated` | A new row is created every time a worker registers ([views.py#L762-L801](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L762-L801)). "Alive" means `updated` within the last 2 minutes ([utils.py#L206-L210](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L206-L210)). |
| `Test` ([L186-L295](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L186-L295)) | The workload. Dev and base settings are flattened into columns (repo, engine name, options, network sha and name, TC); scheduling fields (`priority`, `throughput`, `workload_size`); scaling (`scale_method`, `scale_nps`); ISA and uarch regexes; Syzygy and adjudication; mode-specific fields (`test_mode` ∈ SPRT/GAMES/SPSA/DATAGEN, SPRT bounds and LLRs, `max_games`, genfens args); aggregate trinomial and pentanomial counts; `book_index`; status booleans `approved/passed/failed/finished/deleted/error` | One wide table for every workload type. `workload_type_str()` maps modes to the URL kinds test/tune/datagen ([L294-L295](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L294-L295)). |
| `Result` ([L152-L184](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L152-L184)) | Per (test, machine) counters: trinomial, pentanomial, games, crashes, timelosses, and node and time totals for NPS tracking | `get_or_create(test, machine)` on each assignment ([get_workload.py#L46](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L46)). Machines are per session, so one physical box ends up with many `Result` rows. |
| `SPSARun` / `SPSAParameter` ([L380-L416](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L380-L416)) | SPSA constants (alpha, gamma, A ratio, iterations, pairs per iteration, BULK/BATCHED reporting, SINGLE/MULTIPLE distribution) and each parameter's current `value` with its precomputed `c`/`a` | One-to-one with `Test`. |
| `Network` ([L311-L365](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L311-L365)) | NNUE file metadata: `engine` name, `name`, `sha256` (**first 8 hex chars only**), `default`, `author`; the file sits in `Media/<sha>` with an optional `.zst` copy | Uploaded through the UI or a script. |
| `PGN` ([L367-L378](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L367-L378)) | One uploaded `.pgn.bz2` per batch: `test_id`, `result_id`, `book_index`, `processed` | Plain integer ids, not foreign keys. |
| `LogEvent` ([L297-L309](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L297-L309)) | Audit and error log: author, summary, optional `.log` file in Media, `machine_id`, `test_id` | Holds both user actions (CREATE, APPROVE, STOP…) and worker errors (build failures, crashes). |

Instance-wide settings live in [`Config/config.json`](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Config/config.json): client
version, fastchess repo and ref, `use_cross_approval`, `require_login_to_view`,
`require_manual_registration`, `balance_engine_throughputs`, and X-Accel settings. It
is loaded once per process ([apps.py#L64-L73](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/apps.py#L64-L73)), so
changing it means restarting the server. Engines and books moved into the database
recently and can still be imported from the old `Engines/*.json` files
([import_engines.py](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/management/commands/import_engines.py)). Server
GitHub tokens for private engines are plain files at `Config/credentials.<engine>`
([utils.py#L161-L166](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L161-L166)), and workers keep matching
`credentials.<engine>` files next to the client
([worker.py#L198-L211](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L198-L211)).

## 2. Creating a test

Routes: `/(test|tune|datagen)/new/` ([urls.py#L49](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/urls.py#L49)), handled
by [`create_workload.py`](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py).

1. **Form and presets.** The GET handler renders one form for all three kinds and
   passes every `EngineConfig` as a dict. The browser JavaScript applies presets and
   the default NPS ([create_workload.py#L60-L101](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py#L60-L101)).
   Allowed preset keys for each kind are hard-coded
   ([config.py#L98-L219](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/config.py#L98-L219)).
2. **Validation.** [`verify_workload.py`](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py)
   runs a list of field checkers (e.g. [L73-L126](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py#L73-L126)):
   the engine exists and is enabled, the repo matches `https://github.com/<u>/<r>`
   ([L292-L295](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py#L292-L295)), `Threads=` and
   `Hash=` are present in the options string, the TC parses, the SPRT bounds look like
   `[a, b]`, and the ISA and uarch regexes match at least one known name. Errors are
   collected as strings and sent back as a flash message.
3. **GitHub resolution.** `collect_github_info`
   ([L403-L465](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py#L403-L465)) calls
   `api.github.com/repos/.../branches/<b>` (falling back to `commits/<b>` for tags and
   SHAs) to pin the commit SHA. It takes the **bench** from the form, or failing that
   from the last `Bench: N` / `Nodes: N` in the commit message
   ([L477-L487](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py#L477-L487)). It stores the
   source as a GitHub `zipball/<sha>` URL. Private engines may not use forks
   ([L467-L475](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py#L467-L475)).
4. **Persist.** For SPRT, `lowerllr = ln(β/(1−α))` and `upperllr = ln((1−β)/α)`
   ([create_workload.py#L174-L180](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py#L174-L180)).
   For a tune, an `SPSARun` and its parameters are created in the same transaction
   ([L241-L243](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py#L241-L243)). A warning is
   shown if base is ahead of dev ([L318-L339](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py#L318-L339)).
   A `CREATE` LogEvent is written.
5. **Auto-approve.** `if not use_cross_approval and profile.approver: approved = True`
   ([L124-L125](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py#L124-L125)).

Scripts can also create tests by posting username and password to `/scripts/` with
`action=CREATE_TEST` ([views.py#L674-L685](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L674-L685)).

## 3. Approval workflow and permissions

- **Registration:** open by default. New `Profile`s start with `enabled=False`
  ([models.py#L130](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L130)), and a disabled user cannot create
  tests or register workers ([create_workload.py#L57](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/create_workload.py#L57),
  [views.py#L751](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L751)). Setting `require_manual_registration`
  turns off self sign-up ([views.py#L144-L149](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L144-L149)).
  Enabling users and granting `approver`/`superuser` is done in Django admin; there is
  no in-app UI for it.
- **Test states** come from booleans, with no explicit state field:
  `pending = approved=False, finished=False, deleted=False`;
  `active = approved=True, finished=False, deleted=False`, ordered by
  `-priority, -currentllr`; `completed = finished=True, deleted=False`
  ([utils.py#L180-L195](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L180-L195)).
- **Actions** ([modify_workload.py](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/modify_workload.py)):
  APPROVE, RESTART (`finished=False`), STOP (`finished=True`), DELETE / RESTORE
  (soft delete), and MODIFY (priority, throughput, workload_size, info). Approvers can
  act on any test. Authors can act on their own, except APPROVE
  ([L52-L59](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/modify_workload.py#L52-L59)). Every action writes
  a LogEvent. **Changing priority after approval does not send the test back for
  approval**, so an author can raise their own test's priority without limit.
- **Manage permissions** (engines and books) need `profile.superuser` or a Django
  superuser ([views.py#L584-L586](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L584-L586)). Network upload,
  default and delete need `approver` ([views.py#L539-L541](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L539-L541)).
- **Public view:** every page is public unless `require_login_to_view` is set
  ([views.py#L77-L79](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L77-L79)).

## 4. Work distribution

### Units

- A **workload** in OpenBench means a `Test` row: a test, a tune or a datagen run.
- A **batch** is what one `clientGetWorkload` call returns. Its size is
  `rounds-per-runner = 2 × workload_size × concurrency` games per fastchess process
  ([get_workload.py#L324-L353](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L324-L353)), so
  `workload_size` means "game pairs per concurrent slot" (default 32,
  [models.py#L221](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/models.py#L221)). A 16-thread worker on a 1-thread
  test therefore gets 2 × 32 × 16 = 1024 games. With `-N sockets`, the worker runs one
  fastchess per socket, each with `threads/sockets` concurrency.
- Hyperthreads: on core-odds tests (dev threads ≠ base threads) the thread count is
  halved when logical cores exceed physical cores
  ([L332-L334](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L332-L334)).

### Selection algorithm

[`select_workload`](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L56-L93) runs on every
request. The upstream wiki page is referenced at
[L24](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L24).

1. **Filter** active tests ([L95-L142](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L95-L142))
   down to the ones the machine can run:
   - both engines are in the machine's `supported` list, which is worked out at
     registration from CPU flags, compilers, tokens and OS
     ([views.py#L772-L795](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L772-L795));
   - the machine's `--only` list;
   - the worker's local blacklist (tests whose build failed on it);
   - Syzygy N-man requirements against `syzygy_max`;
   - `--noisy` machines skip any time-based TC;
   - enough threads ([L152-L174](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L152-L174));
   - the ISA and uarch regexes.
2. **Priority is strict:** only tests at the highest priority remain
   ([L131-L133](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L131-L133)).
3. **Focus:** if any remaining test's dev engine is in the machine's `--focus`/`--only`
   list, only those tests remain ([L136-L140](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L136-L140)).
4. **Count threads** that live machines already have on each candidate. When this
   machine has no focus match, machines that focus on a test's engine are left out of
   the count ([L189-L219](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L189-L219)).
   Optionally, `balance_engine_throughputs` divides throughput by the number of tests
   for the same engine ([L67-L69](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L67-L69)).
5. **Ratio** for each test = `(threads_on_it + my_threads) / throughput`. **Fair ratio**
   = total threads / total throughput ([L72-L79](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L72-L79)).
6. **Stickiness:** keep the machine on its current test if `min_ratio/fair > 0.75` and
   `this_ratio/fair < 1.25`. This avoids rebuilding engines
   ([L84-L88](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L84-L88)).
7. Otherwise pick randomly among the tests tied at the minimum ratio, weighted by
   throughput ([L91-L93](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L91-L93)).

Throughput is the share of threads a test gets *within* its priority level, measured
in threads. It is not measured in games or NPS.

### Assignment bookkeeping

Inside `workload_to_dictionary`
([L221-L311](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L221-L311)) the server:

- sets `machine.workload = test.id` ([L50-L52](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L50-L52));
- with `select_for_update` on the test, reads `book_index` and advances it by
  `runners × pairs × (1 or 2)` ([L292-L309](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L292-L309)).
  The book seed is the test id, and each runner starts at `book_index + idx × pairs`
  with `order=random -srand <seed>` ([worker.py#L486-L507](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L486-L507)).
  Openings are therefore spread without overlap across batches, but **nothing records
  which openings were actually played**;
- for SPSA, generates the ± perturbations for this batch, applying the c and r decay
  for the current iteration ([spsa_utils.py#L124-L188](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/spsa_utils.py#L124-L188)).

## 5. Worker ↔ server protocol

The transport is HTTP POST with form-encoded bodies and JSON responses. Every endpoint
is `@csrf_exempt` ([views.py#L713-L926](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L713-L926)). Routes are
at [urls.py#L72-L85](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/urls.py#L72-L85).

### Bootstrap

1. `client.py` is the only file a user downloads. It posts to `clientVersionRef` to
   learn the client repo and ref, then downloads that **GitHub zip of the OpenBench
   repo** and copies the `Client/` files next to itself
   ([client.py#L116-L154](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/client.py#L116-L154)). When a worker raises
   `BadVersionException`, the client downloads the code again and reloads it
   ([L173-L186](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/client.py#L173-L186)).
2. `clientMatchRunnerVersionRef` tells the worker which fastchess repo and minimum
   version to use. The worker builds fastchess with `make` if its copy is missing or
   too old ([worker.py#L954-L1009](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L954-L1009)).
3. `clientGetBuildInfo` (no auth) returns build settings for each engine. The worker
   scans for compilers, tokens, CPU flags, ISA, uarch and huge pages
   ([worker.py#L1026-L1037](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1026-L1037)).
4. `clientWorkerInfo` sends **username and password** plus `system_info` JSON
   ([worker.py#L1040-L1077](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1040-L1077)). The server checks the
   client version, works out `supported`, records the build checksum, and creates a
   **new `Machine`** with a random 32-byte `secret`. It returns `{machine_id, secret}`
   ([views.py#L747-L801](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L747-L801)).

### Every later call

Each call carries `machine_id` and `secret`. `verify_worker`
([views.py#L691-L715](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L691-L715)) rejects the call if the client
version differs, the build checksum changed, or the secret is wrong. All of these come
back as an `error` string starting with "Bad Client Version", and the worker
re-bootstraps on seeing that string ([worker.py#L283-L289](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L283-L289)).

| Endpoint | Sent by worker | Server does |
|---|---|---|
| `clientGetWorkload` | `blacklist[]` | Runs the selection above. Returns `{}` or `{workload: {...}}` ([views.py#L813-L816](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L813-L816)) |
| `clientSubmitNPS` | dev, base and mean NPS from the bench | Updates `Machine.mnps` for display ([L836-L847](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L836-L847)) |
| `clientSubmitResults` | trinomial, pentanomial, crashes, timelosses, illegals, `spsa_delta` | `update_test` ([utils.py#L527-L649](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L527-L649)). Returns `{}` or `{stop: true}` |
| `clientHeartbeat` | test_id | Touches `Machine.updated`. Returns `stop` if the test is finished ([views.py#L879-L889](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L879-L889)) |
| `clientSubmitError` | error and log text | LogEvent plus a `.log` file in Media ([L849-L870](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L849-L870)) |
| `clientBenchError` | error | **Stops the test** (`finished=True`) and logs it ([L818-L834](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L818-L834)) |
| `clientSubmitNPSStats` | nodes and time totals from the PGN | Adds them to the `Result` NPS counters ([L891-L908](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L891-L908)) |
| `clientSubmitPGN` | multipart `.pgn.bz2` | Writes a `PGN` row and saves the file to Media ([L910-L926](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L910-L926)) |
| `api/networks/<engine>/<sha>[/compressed]` | username and password | Streams the network file (zstd if possible) ([views.py#L1002-L1017](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L1002-L1017)) |

### Running a batch (worker side)

[`complete_workload`](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1123-L1191):

1. Download the book (a zip from its URL) and check its sha256. Download each network
   and check the first 8 hex chars of its sha256
   ([utils.py#L196-L272](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/utils.py#L196-L272)).
2. Build each engine from the GitHub zipball with
   `make -j EXE=... [CXX=...] [EVALFILE=...]`, cached as `Engines/<engine>-<sha8>[-<net8>]`
   ([utils.py#L155-L193](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/utils.py#L155-L193), [L274-L328](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/utils.py#L274-L328)).
   If the build fails, the worker blacklists the test locally and reports the error
   ([worker.py#L1231-L1240](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1231-L1240)).
3. Run `bench` with `threads` copies at once. The bench must be deterministic and equal
   the expected value, or the test is **stopped for everyone**
   ([bench.py#L106-L124](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/bench.py#L106-L124), [worker.py#L1262-L1278](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1262-L1278)).
4. **NPS scaling:** `factor = scale_nps / measured_nps`, using dev, base or the mean of
   both ([worker.py#L918-L946](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L918-L946)). Base and increment are
   multiplied by the factor and `timemargin=250` is added. Fixed-node and fixed-depth
   TCs are not scaled ([L859-L898](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L859-L898)).
5. Run `fastchess-ob` once per socket with `-recover -testEnv -concurrency -rounds
   -games 2`, plus adjudication, `-tb`, the openings and `-pgnout`
   ([L1281-L1291](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1281-L1291)). A book whose name contains
   FRC/960/FISCHER switches the variant to `fischerandom`
   ([L440-L448](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L440-L448)).
6. Read fastchess stdout for `Finished game` lines and fold each completed pair into
   trinomial and pentanomial counts ([L545-L592](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L545-L592),
   [L1293-L1343](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1293-L1343)).
7. `ResultsReporter` sends pending deltas, or a heartbeat when there are none, at most
   every `REPORT_INTERVAL = 30 s`. BULK SPSA sends only at the end. A `stop` in the
   response aborts the runners ([L661-L744](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L661-L744)).
8. At the end: send any abnormal terminations (disconnect, stall, illegal) with their
   PGN, then the NPS stats (SPRT and GAMES only), then the compressed PGN if
   `upload_pgns` is set ([L1170-L1191](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1170-L1191)).
9. Poll again. With no work, sleep 60 s, or exit if the worker is in `--fleet` mode
   ([L1428-L1466](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L1428-L1466)). A `openbench.exit` file stops the
   worker cleanly.

Clean-up: engine binaries and PGNs are deleted after a day and networks after a week
([worker.py#L805-L822](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L805-L822)).

## 6. Results, statistics and finishing

`update_test` ([utils.py#L527-L649](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L527-L649)) runs in one
transaction with `select_for_update` on the test row:

- returns `stop` at once if the test is already finished or deleted;
- adds the deltas to the `Test` aggregates, the `Result` row (with `F()` expressions),
  `Profile.games` and `Machine.updated`;
- `error` is set if there was any crash or illegal move;
- **SPRT:** LLR from `PentanomialSPRT` (Fishtest's normalised-Elo method,
  [stats.py#L52-L72](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/stats.py#L52-L72)) or, for older tests,
  `TrinomialSPRT` (BayesElo-based, [L33-L50](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/stats.py#L33-L50)).
  Passed or failed is decided on crossing a bound;
- **GAMES:** finished at `games >= max_games`. "Passed" means wins ≥ losses;
- **SPSA:** adds the summed deltas to each parameter value, clipped to its range.
  Finished at `games >= 2 × pairs_per × iterations`
  ([L603-L613](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L603-L613)). The worker computes the delta as
  `r × c × (W−L) × flip` for each runner ([worker.py#L369-L384](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L369-L384));
- **DATAGEN:** finished, and always passed, at `max_games`.

The workload page loads per-machine rows and summaries (grouped by user, CPU, ISA and
uarch, including NPS) over the JSON API on demand
([view_workload.py#L39-L130](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/view_workload.py#L39-L130)).
Pages are static. I found no polling, websockets or chart library in the templates or
static JS, and SPSA graphs come from offline scripts (`Scripts/spsa/graph_gamma.py`).

PGNs: each batch uploads one `.pgn.bz2`. A single `PGNWatcher` thread, elected through
a lock file, adds them to `Media/PGNs/<test>.pgn.tar` every 15 s
([pgn_watcher.py#L36-L96](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/pgn_watcher.py#L36-L96),
[apps.py#L36-L106](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/apps.py#L36-L106)). They can only be downloaded once
the test has finished, no machine is still on it, and the backlog has been packed
([views.py#L1058-L1087](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L1058-L1087)). I found no code that ever
deletes old PGNs.

## 7. What is painful or dated (input for Plyforge)

Ordered roughly by how much it matters to Plyforge's stated pain points (deployment,
progress tracking, configuration).

**Distribution and correctness**

1. **No leases and no idempotency.** A batch exists only as a jump in `book_index`.
   Dead workers leave holes nobody fills. If a result POST is processed but the
   response is lost, the worker keeps the batch and resends it
   ([worker.py#L741-L744](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Client/worker.py#L741-L744) does not clear `pending`), so
   **results are counted twice**. Plyforge should give each batch an id and make every
   report a cumulative-per-batch upsert.
2. **Overshoot.** `max_games` and SPRT bounds are checked only after the fact. Every
   in-flight batch keeps playing for up to 30 s after the stop and then reports.
3. **Scheduling from a 2-minute liveness window.** Thread counts come from machines
   seen in the last 2 minutes ([utils.py#L206](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L206)), so a
   worker deep in a long build or bench can drop out of the count.
4. **One bad bench, or a crash, on one worker stops the test for everyone**
   ([views.py#L818-L824](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L818-L824)). There is no quorum and no
   way to quarantine a single worker.

**Protocol and identity**

5. Form-encoded POSTs with `error` strings matched by substring ("Bad Client
   Version") stand in for real status codes. No schema, no versioning other than one
   integer, CSRF turned off everywhere.
6. Workers log in with the **user's account password**, sent on every network
   download. A new `Machine` row on every restart means machine history is split up
   and `Result` rows multiply. Plyforge's "URL + token" worker solves this with a
   stable worker identity.
7. Self-update by downloading a GitHub archive of the server's repo at a configured
   ref. That ties the worker version to GitHub, not to the server it talks to.
8. Any change to engine build settings makes **every worker** re-register (the
   checksum check in `verify_worker`).

**Configuration and deployment**

9. Configuration lives in three places: `Config/config.json` (needs a restart), the
   `EngineConfig`/`Book` database rows (raw JSON textarea for presets, with allowed keys
   hard-coded in Python), and `credentials.<engine>` files on both server and workers.
   There is no export or import.
10. Server-side GitHub dependency: test creation calls the GitHub REST API to resolve
    branches; repos must match `https://github.com/...`; sources are GitHub zipballs;
    the bench is scraped from commit messages. Self-hosted git and other forges are
    not supported.
11. No server container. The `Docker/` directory packages only workers
    ([Docker/README.md](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/Docker/README.md)). The server is a Django checkout with
    SQLite by default and a lock-file-elected background thread for PGNs.
12. User admin (enable, approver, superuser) happens in Django admin.

**Data model**

13. One wide `Test` table for SPRT, GAMES, SPSA and DATAGEN, with mode-specific
    columns left unused. Status is six booleans, with no explicit state machine or
    timestamps per transition. The pending/active/completed views are inferred from
    the booleans.
14. Dev and base are flattened columns (`dev_*`, `base_*`). `Engine` rows are
    duplicated per test. Engines, books and networks are referenced by **name
    strings** rather than foreign keys, which is why their names can never change.
15. Engine options are a free-form `Key=Value` string parsed with regexes
    (`extract_option`, duplicated in [utils.py#L168](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/utils.py#L168) and
    [get_workload.py#L313](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/get_workload.py#L313)). `Threads` and
    `Hash` must be present.
16. Network identity is a truncated 8-hex-char sha256.
17. Small validation bugs show the lack of tests: `verify_upload_pgns` never asserts
    ([verify_workload.py#L374-L376](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/workloads/verify_workload.py#L374-L376)),
    and `render()` sets the warning message to `error`
    ([views.py#L95-L96](https://github.com/AndyGrant/OpenBench/blob/8b5367399533eaa3f697d6b39bf8b5cd6a9c3a5c/OpenBench/views.py#L95-L96)).

**Progress tracking and UI**

18. Server-rendered pages with no live updates and no charts (no LLR, Elo or
    SPSA-parameter graphs). Per-machine results load only when asked for.
19. Priority is a strict integer tier that authors can change on their own approved
    tests, and throughput is a dimensionless thread share. Neither is explained in
    the UI, and the first can be used to jump the queue.

**Worth keeping**

- The fairness algorithm (ratio of threads to throughput within a priority tier, a
  ±25 % stickiness band to avoid rebuilds, and focus/only preferences) is simple and
  works well at small-team scale.
- Workers check benches before playing: a deterministic bench that matches the
  expected value is a cheap guard against miscompiles and wrong commits.
- NPS scaling against a per-engine reference NPS, with a choice of dev, base or both.
- Pentanomial counting in the worker (pairs folded as they finish) with
  `book_index` + seed for opening coverage that never overlaps.
- Machine `supported` engine lists worked out at registration from CPU flags,
  compilers, tokens and OS, plus ISA and uarch regex filters on tests.
