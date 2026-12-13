<img src="web/public/rook-wordmark-adaptive.svg" width="267" height="64" alt="Plyforge">

# plyforge

A self-hosted testing service for chess engines, built for small teams. You register
an engine's git repository and start a test between two revisions. The instance splits
the test into batches of games and hands them to the workers that team members run on
their own machines. Each worker builds both revisions, plays the games through
fastchess and reports the results. The test page shows the outcome as it comes in:
the score, the pentanomial counts, Elo with its error bars and the likelihood of
superiority.

plyforge is a modern take on [OpenBench](https://github.com/AndyGrant/OpenBench): one
container and a Postgres database on the server side, and a single Python command on
each worker. It is early in development. The road to v1 is tracked in
[issue #39](https://github.com/prozn/plyforge/issues/39).

## Running it

`compose.yml` and `.env.example` deploy an instance with Docker Compose; the comments
in both explain the settings. [`docs/deploy.md`](docs/deploy.md) covers reverse
proxies (nginx, Apache, Caddy), backups, restores and upgrades. To work on plyforge, or to run a local instance and
worker for manual testing, see [`CONTRIBUTING.md`](CONTRIBUTING.md).

When a test saves PGNs, the worker queues compressed games under `pgns/pending`
in its home directory. It uploads one Batch at a time while play continues and
resumes after a restart. Each instance has its own queue. If it exceeds 512 MiB,
the worker logs a warning and drops the oldest uploads until it fits. Missing
games in the download have no effect on reported results.

## Worker versions

A worker keeps to its instance's version by itself. When the instance is on another
version, the worker finishes its Batch and relaunches as
`uvx plyforge-worker@<instance version>` with the same arguments.
`plyforge-worker --no-auto-update` turns this off, and the worker saves the setting;
`--auto-update` turns it back on. A worker that stays behind keeps getting work for as
long as the instance accepts its protocol version, shown as "Out of date" on the
Workers page. Once the instance stops accepting it, every call the worker makes is
refused and it is shown as "Needs upgrade" until it is upgraded.

Each worker release pins its own fastchess release, which it downloads on first use.

For Linux hosts, `worker/Dockerfile` builds a worker image with gcc, clang (with
`llvm-profdata`), rustup, make and git; `just worker-image` builds it. It has
auto-update off by default: rebuild it at the instance's version to update it, or see
the Dockerfile's comments to turn auto-update on.

## Webhook payloads

New webhook events use Public view redaction even on closed instances. Worker names
appear as owner plus short ID, worker token labels are null, private revisions use
short hashes, and test action lists are empty. Redelivery sends the snapshot saved
when the event was queued, including events queued before this change.

## Credits

plyforge builds on the work of these open-source projects:

- **[Fishtest](https://github.com/official-stockfish/fishtest)**, Stockfish's testing
  framework. plyforge's statistics are a port of Fishtest's `LLRcalc`, `stat_util`,
  `sprt` and `brownian` modules: pentanomial log-likelihood ratios, SPRT bounds,
  normalised Elo, and the median-unbiased Elo estimate with its confidence interval.
  The tests check plyforge's results against values that Fishtest's own code produces.
  The theory comes from Michel Van den Bergh's notes, which Fishtest's code cites.
- **[OpenBench](https://github.com/AndyGrant/OpenBench)** by Andrew Grant is the
  model for plyforge: a distributed testing framework for a team's own engines, with
  contributed workers that build each revision from source. plyforge follows its
  conventions where it can, such as building engines with `make EXE=<name>`.
- **[fastchess](https://github.com/Disservin/fastchess)** plays the games. Each worker
  downloads a pinned fastchess release and checks its hash.

The research behind the design, with links to the exact upstream sources, is in
[`docs/research/`](docs/research/).

plyforge itself is built with FastAPI, SQLAlchemy, Alembic, Pydantic, React, TanStack
Query and Router, Tailwind CSS, shadcn/ui and Orval.
