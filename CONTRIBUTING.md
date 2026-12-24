# Contributing to Plyforge

## Layout

| Path | What it is |
|---|---|
| `protocol/` | `plyforge-protocol`: the Pydantic models shared by the instance and its workers |
| `server/` | `plyforge`: the instance (FastAPI, SQLAlchemy, Alembic) and its scenario tests |
| `worker/` | `plyforge-worker`: the worker that builds engines and plays games |
| `web/` | The React SPA (Vite, TanStack Query and Router, Tailwind, shadcn/ui) |
| `tools/` | Scripts the `justfile` runs, and the test fakes |

The Python packages form one uv workspace on Python 3.14. `web/` is a plain pnpm package.

## Getting started

You need uv, pnpm and, for tests that touch a database, Docker.

```sh
uv sync
uv run just setup       # Python and web dependencies
uv run just             # list the recipes
```

`just` comes from the `rust-just` dev dependency, so `uv run just …` works without
installing it. Every task has a recipe; add one rather than documenting a command.

| Recipe | What it runs |
|---|---|
| `just lint` | `ruff format --check`, `ruff check`, ty, Biome, `tsc`, the API drift check and the version check. No database or Docker. |
| `just fix` | The formatters and safe lint fixes |
| `just test` | The server's scenario tests in one process (Docker for Postgres) |
| `just test-parallel` | The same tests across up to four pytest processes, each with its own Postgres container |
| `just test-worker` | The worker's tests, including the `native` ones that probe this machine's real toolchain (plain `pytest` leaves those out) |
| `just test-web` | Vitest |
| `just e2e` | Playwright against the built image under Compose. Pass a spec file or `--grep` to focus the run, for example `just e2e phone-layout.spec.ts --grep 'every page fits the screen'`. |
| `just worker-image` | Build the optional Linux worker image (`worker/Dockerfile`) |
| `just generate` | Regenerate `web/openapi.json` and the Orval client |
| `just migration "message"` | Autogenerate an Alembic migration |
| `just record-toolchain` | Record this machine's compiler outputs into `tools/toolchain_outputs/` for the probe tests |
| `just record-topology NAME` | Record this machine's CPU topology into `tools/topology_outputs/` for the topology probe tests |
| `just serve`, `just worker` and friends | A local instance and worker for manual testing; see [below](#running-a-local-instance-and-worker) |
| `just smoke` | Mudskipper, a small real engine, plays a few real fastchess games through this checkout's worker against the built image. Needs Docker, the network, rustup, make and git. |
| `just upgrade-test VERSION` | Seeds an instance on release `VERSION`'s image, upgrades it to the built image and checks the data survived |
| `just test-tools` | The tests of the release tooling in `tools/` |
| `just version-check [vX.Y.Z]`, `just bump X.Y.Z` | Check or set the one version the packages share; see [Releasing](#releasing) |
| `just ci` | Everything but the smoke and upgrade tests: lint, pytest, the tools' tests, `alembic check`, Vitest, the image build and Playwright |

Run `just ci` before you open a pull request.
Lint finishes regenerating the API client first. Then `just test-parallel` runs alongside
the tools' tests, worker tests, Alembic check, Vitest and end-to-end tests, which run in
that order.
On machines with limited memory, use `PYTEST_XDIST_AUTO_NUM_WORKERS=2 uv run just ci`
to limit the server tests to two processes.

## Running a local instance and worker

To try a change by hand, run an instance and a worker on your machine. They keep their
state in `.dev/` and a Postgres container called `plyforge-dev-db` on port 55432.
The dev instance uses that container’s `pg_dump` and `pg_restore` for backups and
upgrades, so you don’t need PostgreSQL client tools on the host.

1. **Start the instance:** `uv run just serve`. It starts the dev Postgres, builds the
   SPA and serves everything on <http://localhost:8000>. On the first start the log
   prints a one-time `/setup?token=…` link. Open it and create the admin account.
2. **Create a worker token:** on the Worker tokens page, create a token and copy it.
   The instance shows it only once.
3. **Start a worker:** `uv run just worker --token plfw_…` in a second terminal. The
   worker saves its config in `.dev/worker`, so later runs need only
   `uv run just worker`. It needs git, `make` and a C/C++ compiler to build engines,
   and network access on its first run to download fastchess. At startup it probes
   its toolchain and logs what it found; `--cc`/`--cxx` pin a compiler's paths,
   `--hide clang` leaves one out and `--syzygy DIR` points it at Syzygy tables. It
   plays on one CPU per physical core of the fastest cores and logs what it leaves
   idle; `--threads N`, `--cores all` and `--cpus 0,2,4-7` change that.
4. **Register an engine and start a test:** on the Engines page, add a repository
   whose build directory produces an engine with `make EXE=<name>`, as OpenBench
   expects. The dev instance also accepts `file://` URLs for repositories on your
   disk. Then start a test on the New test page and watch the worker pick it up.

To work on the SPA with hot reload, run `uv run just serve-api` and
`uv run just web-dev` instead of `just serve`, and open <http://localhost:5173>. The
worker still connects to port 8000, because Vite proxies only the browser's routes.

To run a `plyforge` command against the dev instance, stop `just serve` and use
`uv run just plyforge …`, for example `uv run just plyforge backup > dev.tar` or
`uv run just plyforge access report`. It sets the same `PLYFORGE_*` variables as `just serve`.

`uv run just dev-reset` deletes the dev database, the repository mirrors and the worker
config, so the next `just serve` prints a new setup link.

The stub engine that the tests use (`tools/stub_engine.py`) builds and answers UCI but
can't play legal moves, so real fastchess games need a real engine. Its `datagen` writes
well-formed Training data, but the games in it aren't legal chess either.

## Coding standards

### Python

- `ruff format`, and the ruff rules selected in `pyproject.toml`.
- ty must report no errors.
- `TC` keeps runtime-only imports out of type-checking blocks where frameworks read
  annotations: Pydantic models and SQLAlchemy models are listed as
  `runtime-evaluated-base-classes`, and FastAPI route modules (`server/src/plyforge/api/`)
  may import their annotation types normally. Put FastAPI dependencies in
  `plyforge/api/deps.py` for the same reason.
- ORM models (`plyforge.models`) stay separate from the API models
  (`plyforge.api.schemas`) and the protocol models.

### TypeScript

- Biome's recommended rules, with the React hooks rules, `noExplicitAny`,
  `noNonNullAssertion` and `noTsIgnore` as errors.
- `tsc` with `strict` and `noUncheckedIndexedAccess`.

### Lint and type findings

Fix the cause, never loosen the checker config, and suppress only as a last resort.
The rules are in [`AGENTS.md`](AGENTS.md#lint-and-type-findings).

In review, a diff to the ruff or ty sections of `pyproject.toml`, `web/tsconfig.json` or
`web/biome.json` is a hard finding unless the PR description gives its reason. Additions
count too.

### The API and its generated client

- The server's Pydantic models are the source of truth ([ADR 0001](docs/adr/0001-spa-with-generated-client.md)).
- `web/openapi.json` and `web/src/api/generated/` are generated. Never edit them by hand:
  change the server, run `just generate` and commit the result. `just lint` regenerates
  both and fails on any difference from git, so `git add` the regenerated files before
  you run `just lint` locally.
- Route function names are the `operationId`s and so the generated function names.
  Choose them with care, and don't rename them casually.
- Errors are RFC 9457 problem details. Raise `plyforge.problems.Problem` with a `type`
  that names the kind of problem.
- Lists take `limit` and `offset` and return a `Page` with `total`. A chart's series,
  such as a test's history, is one object rather than a list of resources.
- The SPA talks only to `/api/v1`, apart from the browser-only flows under `/auth`.
- Record every change people make in the audit log (`plyforge.audit`). A route takes
  `CurrentAuditor`, or `AdminAuditor` for admins only and `DatagenAuditor` for the
  datagen permission, in place of the signed-in user,
  or `SessionAuditor` for what no API token may do: managing tokens, and setting a
  password or an Engine credential (`AdminSessionAuditor` for webhooks, admins only).
  It calls `auditor.record(action, subject, details=…)` before it commits, so the
  entry commits with the change. Changes made outside a signed-in request, such as joining or
  a worker connecting, call `audit.record` with their actor; what the instance does by
  itself to a test goes through `audit.record_test_event`. A new kind of change is a
  new `AuditAction`, which needs no migration, and a label in
  `web/src/pages/auditLabels.ts`; audit labels and formatting for test settings live
  with their descriptors in `web/src/pages/testSettings.ts`. Details hold what changed as
  `{"<setting>": {"from": …, "to": …}}`, and only `CREDENTIAL_SET` for a credential:
  never its value.

### Database

- Every schema change is an Alembic migration (`just migration "…"`); migrations are
  forward-only. `just ci` runs `alembic check`, which fails when models and migrations
  disagree.

## Tests

Test behaviour through the highest seam that can see it, never private functions or
ORM internals. Fake only true external boundaries: processes such as fastchess and
compilers, git hosts, the clock, randomness and outgoing HTTP.

- **Server scenario tests** (`server/tests/`): the real app over the httpx2 ASGI
  transport against a real Postgres from testcontainers. Migrations run once per
  session and each test runs in a transaction that is rolled back. The `instance`
  fixture is a running instance; `start_instance` starts one, and starting it again
  in the same test is a restart. `instance.clock` controls time, and
  `instance.draws` chooses the signs an SPSA test draws next.
  `instance.events(path)` reads an event stream event by event, as a browser would.
  Webhooks go to `instance.webhooks`, a receiver in `tools/webhook_receiver.py`, and
  are sent only when the test calls `instance.deliver_webhooks()`, which runs one pass
  of the background task that polls every 10 seconds on a real instance.
  Fakes for the true boundaries live in `tools/`: `stub_engine.py` (a bare git repo
  holding a C engine, served over `file://`) and `fake_fastchess.py` (replays
  recorded fastchess stdout from `tools/fastchess_streams/`) and `fake_github.py` (GitHub's
  OAuth authorize page, token exchange and `/user`, with classic token scopes, reached over an
  `httpx2.MockTransport`) and `private_git_host.py` (bare repos over smart HTTP that only a
  token can read, for private Engines) and `pg_in_container.py` (runs the real `pg_dump` and
`pg_restore` inside the tests' Postgres container: the `pg_tools` fixture is a
`pg_bin_dir` of them, for startup migrations, backups and restores). Record a new stream
  rather than hand-writing one; the module docstring says how.
- **Statistics** (`server/tests/test_stats.py`): `plyforge.stats` is pure maths, so it is
  tested directly. Expected values in `data/stats_fixtures.json` come from the worked
  examples in the research, never from re-deriving the formulas in the test. A case from
  elsewhere, such as the ETA cases recorded from Fishtest's maths, has its source named
  in the file. Nothing downloads or runs Fishtest's code.
- **viriformat** (`server/tests/test_viriformat.py`): the reader runs against Training data
  recorded from a real engine in `server/tests/data/viriformat/`, whose README says where
  each recording came from and how to make another. Corrupt cases are derived from a
  recording in the test.
- **Toolchain probe** (`worker/tests/test_toolchain_probe.py`): the probe table runs
  against recorded tool outputs in `tools/toolchain_outputs/` through the fake command
  runner in `tools/fake_toolchain.py`, which the worker's scenario tests use too.
  Record a new output with `just record-toolchain` rather than writing one, and add
  where it came from to `fake_toolchain.py`'s list. Tests marked `native` run the real
  tools; `just test-worker` includes them.
- **CPU topology and pinning** (`worker/tests/test_cpus.py`, `test_pinning.py`): the
  topology probe runs against recorded sysfs trees, Windows processor records and macOS
  sysctls in `tools/topology_outputs/`, loaded by `tools/fake_topology.py`. Record a new
  one with `just record-topology` and add where it came from to that file's list. The
  pinning tests start real processes on Linux.
- **Web** (`web/src/**/*.test.{ts,tsx}`): Vitest for logic that lives only in the SPA.
  A test that renders imports `web/src/testing/dom.ts`, which gives each test an empty
  `container` to `mount` into and cleans up after it. One of a whole page stubs `fetch`
  and opens it with `openPath` from `web/src/testing/page.tsx`.
- **End to end** (`web/e2e/`): Playwright against the built image under compose. `worker.ts`
  has a worker that speaks the protocol by hand. To look at a page with real data, run
  `just e2e workers-pages.spec.ts`: it leaves screenshots in `web/test-results/`.
- **Release tooling** (`tools/tests/`): the version check and bump, the image tags and
  the previous release, on copies of the version files and lists of tags. `just smoke`
  and `just upgrade-test` are end-to-end checks themselves, run in CI rather than
  tested.

### Keeping tests fast and deterministic

- **Pick seams per behaviour, then the highest one that can see it.** Wiring,
  permissions and error mapping show through the API: one scenario test per outcome or
  error kind. A table of inputs to a deep module (`books.take_in`, `spsa.Schedule`,
  `stats`) shows at that module's interface. A `RawWorker` drives the protocol call by
  call; start a real `Worker` only for what the worker loop alone does. Put this split
  in the seams you propose before a TDD cycle.
- **Parametrize over code paths, not inputs.** Cases that differ only in the input to
  one check belong in a unit test. Where one scenario case stands for several, say so
  in its docstring.
- **Set up only what the test asserts on.** Don't register the stub engine, join
  members or start a worker for a test that never uses them. Session fixtures pay the
  shared costs (the app, the stub engine template, engine builds), so per-test setup
  should be copies and rows.
- **Wait for events, not time.** Wait for the thing you mean (`hook.delivery_after`,
  `stream.next_event`, an `anyio.Event`) under `anyio.fail_after`, and move time with
  `instance.clock`. Where a real interval can't be avoided, such as
  `worker.report_interval` or a fastchess pause, make it a generous multiple of what it
  waits for and say why.
- **Requests take turns on the test's connection.** Each session on the rolled-back
  connection is a savepoint, so `Database` lets one task at a time use it. A test that
  needs requests to really run at once, such as locks or races, takes `own_database`.
- **Run timing-sensitive tests under load before pushing:**
  `uv run python -m cProfile -o /dev/null -m pytest <test>` runs about 1.5× slower and
  shows races that pass at full speed.

New behaviour comes with tests; there is no coverage gate.

## GitHub CI

`.github/workflows/ci.yml` runs the recipes on pull requests and pushes to `main`,
each job only when the paths it tests change: lint (always), the server tests and
Alembic check, the worker tests on Linux and Windows, Vitest, Playwright, and the smoke
test. The Windows worker job also runs weekly if worker code changed that week. "CI
passed" is the one required check: it fails if any job that ran failed. Run the
workflow by hand (Actions → CI → Run workflow) to run every job.

The Windows job installs the toolchain the way `docs/workers.md` documents it: MSYS2
UCRT64 with gcc, clang and Rust, with the tests run from the UCRT64 shell.

Renovate (`.github/renovate.json5`) opens grouped dependency updates every Monday.

## Releasing

The instance, the worker and the protocol share one version, in each package's
`pyproject.toml` and the protocol pins. `compose.yml` names its major version, the image
tag a deployment follows unless `.env` sets `PLYFORGE_VERSION`. To release `X.Y.Z`:

1. On a branch, `uv run just bump X.Y.Z` sets all of them, updates `uv.lock` and
   regenerates the API schema and client, which carry the version. Merge it.
2. Tag the merge commit `vX.Y.Z` and push the tag.

`.github/workflows/release.yml` then runs the whole CI matrix and checks the versions
against the tag. It builds the amd64 and arm64 images, and runs `just upgrade-test`
from the previous release (v1.0 has none, so it skips this). Only then does it publish:

- `ghcr.io/prozn/plyforge` as `X.Y.Z`, `X.Y` and `X`. Compose follows `X`, so a pull
  brings minor and patch releases but never a new major.
- `ghcr.io/prozn/plyforge-worker:X.Y.Z`.
- `plyforge-protocol` and `plyforge-worker` on PyPI, by trusted publishing.
- The GitHub release, with notes grouped by the `breaking`, `feature` and `fix` labels
  (`.github/release.yml`) and the packages attached.

## Pull requests

Pull requests are squash-merged. Label them `feature`, `fix` or `breaking` for the
release notes.
