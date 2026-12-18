<img src="web/public/rook-wordmark-adaptive.svg" width="267" height="64" alt="Plyforge">

# plyforge

A self-hosted testing service for chess engines. You register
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

## Key features

- SPRT & Fixed Game Tests, SPSA Tuning
- Live charts (SPSA Parameters, SPRT LLR & Elo, Pentanomial)
- Layered test defaults (site-wide, engine, presets) for quick test creation
- Webhook notiifications (Discord, Slack, generic signed JSON)
- Single command worker deployment

## Running it

`compose.yml` and `.env.example` deploy an instance with Docker Compose; the comments
in both explain the settings. [`docs/deploy.md`](docs/deploy.md) covers reverse
proxies (nginx, Apache, Caddy), backups, restores and upgrades. To work on plyforge, or to run a local instance and
worker for manual testing, see [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Running a worker

Create a worker token in the WebUI, then run a worker with the following command:

```sh
uvx plyforge-worker --url https://plyforge.example --token plfw_…
```

The worker updates itself to the instance's version. [`docs/workers.md`](docs/workers.md)
covers its options, versions, PGN uploads and the Linux Docker image.

The worker requires that the host system has the required build toolchain installed (unless running a
docker worker). The worker will not install build tools automatically. [`docs/workers.md`](docs/workers.md#installing)
has the install route for each OS, service recipes for systemd, launchd and Task
Scheduler, and a note on hybrid CPUs.

## License

plyforge is free software, licensed under the
[GNU General Public License v3.0 or later](LICENSE).

## Credits

plyforge builds on the work of these open-source projects:

- **[Fishtest](https://github.com/official-stockfish/fishtest)**, Stockfish's testing
  framework. plyforge's statistical calculations implement Michel Van den Bergh's SPRT
  and Elo formulas, using Fishtest's statistical modules (`LLRcalc`, `stat_util`,
  `sprt` and `brownian`) as an algorithmic reference: pentanomial log-likelihood
  ratios, SPRT bounds, normalised Elo, and the median-unbiased Elo estimate with its
  confidence interval. The tests check plyforge's results against worked examples of
  the same maths.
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
