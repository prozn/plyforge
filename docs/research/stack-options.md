# Modern stack options

> **Superseded in part.** [ADR 0001](../adr/0001-spa-with-generated-client.md) chose a React SPA over Jinja/htmx, and [ADR 0002](../adr/0002-postgres-single-process.md) chose Postgres over SQLite. The rest still stands as background.

Research for [#8](https://github.com/prozn/plyforge/issues/8). Versions and maintenance status are as of **2026-11-26**. They were taken from each project's GitHub releases API, PyPI JSON API or npm registry on that date unless another source is cited. This note lays out the trade-offs and ends with a recommendation. The decision itself belongs to [#9](https://github.com/prozn/plyforge/issues/9).

## Constraints that drive the choice

- **Scale.** One team, tens to low hundreds of workers. Workers poll for work and report results, and a few people watch the dashboards. That is a few requests per second at most, so raw throughput does not decide anything here.
- **Deployment.** One host with `docker compose up`. Deployment and configuration are the main pain points with OpenBench, so the fewer moving parts (containers, build steps, services to configure), the better.
- **Languages.** The worker is Python. The server should be Python or TypeScript, with no compiled server or worker.
- **Live charts.** LLR over time for SPRT tests and parameter values over time for SPSA tests. Updates are pushed from the server to the browser.

## 1. Server framework

| Option | Current version | Status | Notes |
|---|---|---|---|
| **FastAPI** | 0.165.0 (2026-11-18) | Very active, still on 0.x versions | Pydantic models, OpenAPI generated for free, **built-in SSE since 0.135.0** |
| **Litestar** | 2.25.0 (2026-10-18) | Active; v3 has slipped | Built-in SSE and WebSockets, more batteries than FastAPI, smaller maintainer team |
| **Django** | 6.1.3 (6.1 released 2026-08-05) | Very active; 6.2 LTS due April 2027 | Admin, auth, ORM, migrations and template partials built in; needs extra parts for real-time |
| **TypeScript (Hono / Fastify on Node 26 LTS)** | Hono 4.13.23, Fastify 5.12.8, Node 26.13.1 "Lithium" LTS | Very active | Can't share models with the Python worker |

**FastAPI.** The release notes list 0.165.0 on 2026-11-18, and the project still uses 0.x version numbers ([release notes](https://fastapi.tiangolo.com/release-notes/)). Server-Sent Events are native: `fastapi.sse.EventSourceResponse`, "added in FastAPI 0.135.0", sends a keep-alive ping comment every 15 s and documents resuming from `Last-Event-ID` ([SSE tutorial](https://fastapi.tiangolo.com/tutorial/server-sent-events/), [SSE reference](https://fastapi.tiangolo.com/reference/sse/)). Request and response models are Pydantic classes, so a shared `plyforge-protocol` package of Pydantic models could be imported by both the server and the Python worker. Persistence, auth and admin are not included: the usual pairing is SQLAlchemy 2.1 (rel_2_1_9, 2026-11-16) or SQLModel (0.0.50, 2026-11-13, by the FastAPI author) with Alembic 1.20.1 for migrations. Uvicorn 0.54.0 (2026-09-25) or Granian 2.8.9 (2026-11-20) serves it.

**Litestar.** The latest release is 2.25.0 (GitHub releases, 2026-10-18). It has a `ServerSentEvent` response class ([responses docs](https://docs.litestar.dev/2/usage/responses.html)) and first-class WebSockets ([websockets docs](https://docs.litestar.dev/2/usage/websockets.html)). The project's own posts say v3 "would probably release some time within 2026" but was "blocked by a lack of maintainer resources", with a Q3–Q4 2026 target ([v3 announcement](https://litestar.dev/blog/v3-announcement), [about](https://litestar.dev/about.md)). Technically it is a good fit, but there is a bigger-than-usual risk of a v2→v3 migration soon after starting.

**Django.** Django 6.1 was released on 2026-08-05 (features include model field fetch modes, database-level `on_delete` and mailers). Django 6.2 LTS is scheduled for April 2027 with support until April 2030 ([6.1 release notes](https://docs.djangoproject.com/en/6.1/releases/6.1/), [download / roadmap](https://www.djangoproject.com/download/)). Django 6.0 added **template partials** (`{% partialdef %}` / `template#partial`), which suit htmx well. It also added a **Tasks framework**, but that "has no worker": the built-in backends are for development and testing only ([6.0 release notes](https://docs.djangoproject.com/en/6.0/releases/6.0/)). The free admin, auth and migrations count for a lot in a small-team tool. The cost is real-time: WebSockets need Channels (4.3.2, last released 2025-11-20 per PyPI, so it moves slowly) plus a channel layer, usually Redis. SSE is possible with an async `StreamingHttpResponse` under an ASGI server ([request/response docs](https://docs.djangoproject.com/en/6.1/ref/request-response/#streaminghttpresponse-objects)), but with nothing built in for keep-alive or IDs.

**TypeScript.** Hono (4.13.23, with a 5.0.0-rc.1 on npm `next`) and Fastify (5.12.8) are both healthy, and Node 26 is the current LTS line ([Node release index](https://nodejs.org/dist/index.json)). Node can run `.ts` files directly by stripping types ([Node TypeScript docs](https://nodejs.org/api/typescript.html)), so no build step is needed for the server. The decisive downside here is that **the worker is Python**: the protocol types would be defined twice (or generated from OpenAPI/JSON Schema), and the team would maintain two toolchains. A TS server only pays off when paired with a TS SPA front end, and §4 argues an SPA isn't needed.

**Trade-off summary.** FastAPI is the leanest route to typed HTTP endpoints shared with the worker, plus native SSE. Django gives the most for free (admin, users, migrations), but real-time is its weak spot. Litestar sits between the two, with a pending major release. A TS server adds a second language for no gain once the worker is Python.

## 2. Real-time updates: SSE vs WebSockets

The data only flows one way: the server pushes new LLR points and SPSA parameter snapshots to browsers. Workers talk to the server in request/response style (fetch work, post results), which plain HTTP already handles. OpenBench works that way too.

- **SSE** is plain HTTP. The browser's `EventSource` reconnects automatically and sends `Last-Event-ID` so the server can resume ([HTML spec, server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html)). It passes through ordinary reverse proxies, auth cookies and logging unchanged. One caveat: over HTTP/1.1, browsers allow only **6 connections per domain**, shared across tabs, and Chrome and Firefox have marked that "Won't fix". Over HTTP/2 the limit is negotiated and defaults to 100 ([MDN EventSource](https://developer.mozilla.org/en-US/docs/Web/API/EventSource)). The fix is to multiplex: one SSE stream per page, with every subscription carried on it. Putting an HTTP/2 reverse proxy (Caddy or nginx) in front also removes the limit.
- **WebSockets** are bidirectional. Nothing here needs browser→server messages beyond ordinary form posts. They add a separate protocol with its own reconnect logic, proxy configuration and auth path. In Django they also bring in Channels plus Redis (§1).
- **htmx support:** htmx 4 ships SSE as the `hx-sse` extension ([htmx 4.0.0 announcement](https://four.htmx.org/announcements/2026-08-28-htmx-4.0.0-is-released)). For charts, a small script that calls `new EventSource(...)` and appends to the chart's data is simpler than htmx swaps anyway.

**Verdict:** SSE. With one server process, the fan-out can be an in-process `asyncio` broadcast with no Redis. If the server ever runs several processes, that becomes Postgres `LISTEN/NOTIFY` or Redis pub/sub.

## 3. Storage: SQLite vs Postgres

| | SQLite | Postgres |
|---|---|---|
| Current version | 3.54.1 ([sqlite.org](https://www.sqlite.org/index.html)) | 19.0, released 2026-11-19; 18.7 is the previous major ([versioning policy](https://www.postgresql.org/support/versioning/), [versions.json](https://www.postgresql.org/versions.json)) |
| Extra containers | None (a file on a volume) | One `postgres` service, credentials, health check |
| Concurrency | WAL: "readers do not block writers and a writer does not block readers", but "there can only be one writer at a time" ([WAL docs](https://www.sqlite.org/wal.html)) | Full MVCC, many concurrent writers |
| Caveats | "WAL does not work over a network filesystem". All processes must be on one host ([WAL docs](https://www.sqlite.org/wal.html)). Fine for one compose host with a local volume. | Major-version upgrades need `pg_upgrade` or dump/restore ([pg_upgrade docs](https://www.postgresql.org/docs/current/pgupgrade.html)) |
| Backup | Online backup API, or continuous replication to S3 or a file with Litestream 0.5.18 (2026-11-03) ([litestream.io](https://litestream.io/)) | `pg_dump`, or WAL archiving |
| Python drivers | stdlib `sqlite3`; `aiosqlite` 0.22.1 | psycopg 3.3.9, asyncpg 0.32.0 |

Write load is tiny: one result POST per worker every few seconds to minutes, which is well within a single SQLite writer. Most of the deployment pain OpenBench users report is moving parts and configuration, and SQLite removes a whole service and its credentials. The real risks are long write transactions causing `SQLITE_BUSY` (the WAL docs warn that readers and writers do not always avoid it). Mitigations: keep transactions short, set `busy_timeout`, and route writes through one process. Use an ORM (SQLAlchemy, or Django's), so moving to Postgres later is a connection string change plus a data migration rather than a rewrite.

**Verdict:** start on SQLite in WAL mode behind SQLAlchemy/Alembic. Choose Postgres from the outset only if the server will run as more than one process, or the team wants `LISTEN/NOTIFY`.

## 4. Front end

**Server-rendered pages with htmx vs an SPA.**

- **htmx:** 2.0.11 (2026-11-01) is npm `latest`. 4.0.2 (2026-11-18) is npm `next`. The announcement says "htmx 2 will continue to be supported indefinitely", and 4 stays on `next` "until some point in early 2027". 4.0 moved to `fetch()` and made attribute inheritance explicit ([htmx 4.0.0 announcement](https://four.htmx.org/announcements/2026-08-28-htmx-4.0.0-is-released)). Pages are rendered by the Python server with Jinja or Django templates, there is no Node build step, and it ships as a single vendored `.js` file. This fits a CRUD-heavy admin UI: test lists, a create-test form, worker and machine tables, and approval buttons.
- **SPA (SvelteKit / React):** Svelte 5.59.2 and React 19.3.1 are current. An SPA adds a Node toolchain, a build stage in the Dockerfile, a JSON API for everything, and duplicated types. It earns its place with heavy client-side interaction. Here the only rich client-side piece is the charts, and they work fine as isolated islands on server-rendered pages.

**Chart libraries for LLR and SPSA history.**

| Library | Version | Fit |
|---|---|---|
| **uPlot** | 1.6.32 (2025-03-14), repo still active (commits 2026-11) | Time-series only, about 50 KB, "166,650 data points in 25ms" (the author's own benchmark) ([README](https://github.com/leeoniya/uPlot)). Ideal for many SPSA parameter lines with long histories. Plain API: `u.setData()` on each SSE message. Infrequent releases and a minimal API, so you build legends and tooltips yourself. |
| **Apache ECharts** | 6.1.0 (2026-05-19) | Full-featured: zoom, tooltips, many chart types, canvas or SVG ([echarts.apache.org](https://echarts.apache.org/)). Larger bundle. Good if richer interaction is wanted. |
| **Chart.js** | 4.6.2 (2026-11-23) | Most widely known, with a decent API. Slower than uPlot with many points and series ([performance docs](https://www.chartjs.org/docs/latest/general/performance.html)). |

An SPSA test with dozens of parameters over thousands of iterations is exactly the data shape uPlot is built for. An LLR line with its bounds is trivial in any of the three.

**Verdict:** server-rendered Jinja + htmx 2.x (move to 4 once it becomes `latest`), plus uPlot chart islands fed by SSE.

## 5. Python tooling

| Tool | Version | Role / status |
|---|---|---|
| **uv** (Astral) | 0.13.10 (2026-11-24) | Installs Python, manages projects and lockfiles (`uv.lock`), and handles workspaces, so the server and worker can live as members of one repo ([docs](https://docs.astral.sh/uv/), [workspaces](https://docs.astral.sh/uv/concepts/projects/workspaces/)). Has an official Docker integration guide ([docs](https://docs.astral.sh/uv/guides/integration/docker/)). Also simplifies worker install: `uv run` / `uvx`. |
| **ruff** (Astral) | 0.17.6 (2026-11-19) | Linter and formatter in one; replaces flake8, isort and black ([docs](https://docs.astral.sh/ruff/)). |
| **ty** (Astral) | 0.0.112 (2026-11-26) | Fast type checker and language server. The README says "currently in [beta]", with 0.0.x versions and no stable API yet ([repo](https://github.com/astral-sh/ty)). |
| **Pyrefly** (Meta) | 1.5.0 (2026-11-19) | Fast type checker; its README says it is stable ([repo](https://github.com/facebook/pyrefly)). |
| **Pyright** (Microsoft) | 1.1.414 (2026-09-09) | Mature, strict, widely used through Pylance ([repo](https://github.com/microsoft/pyright)). |
| **mypy** | 2.4.1 (2026-10-28) | The reference checker; slower than the others. |
| **Python** | 3.15 (released 2026-10-09; 3.14 until 2030-10) ([endoflife.date](https://endoflife.date/python), [python.org](https://www.python.org/downloads/)) | Target 3.14+ for the worker, since engine-host Python versions vary. The server image can pin 3.15. |

**Verdict:** uv workspace (`server/`, `worker/`, shared `protocol/`), ruff for lint and format, and Pyright *or* Pyrefly in CI for a stable gate. Re-evaluate ty once it reaches stable.

## 6. Deployment shape

The recommended stack gives a compose file with **one service**: a Python image running Uvicorn or Granian, serving the API, the HTML pages, static JS (htmx and uPlot, vendored, no build) and SSE, with SQLite on a named volume. An optional Caddy service adds TLS and HTTP/2 (which also removes the SSE connection cap). Configuration can be a single `.env` or TOML file validated by pydantic-settings ([docs](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)). The Postgres variant adds one `postgres` service.

## Recommendation

**Recommended: FastAPI + SSE + SQLite (WAL, SQLAlchemy/Alembic) + Jinja/htmx 2 + uPlot, managed with uv / ruff / Pyright (or Pyrefly).**
One language end to end, Pydantic protocol models shared with the worker, native SSE, a single container with no Node build, and no database service. It covers the deployment and configuration pain points most directly.

**Alternative: Django 6.x (6.2 LTS from April 2027) + Postgres 19 + template partials/htmx + uPlot, with SSE through async `StreamingHttpResponse`.**
Choose this if a built-in admin, user accounts and permissions, and Django's migration story outweigh the extra service and the weaker real-time story. Avoid WebSockets/Channels in this variant to stay off Redis.

Not recommended: a TypeScript server (a second language beside the Python worker), an SPA front end (a build toolchain only the charts would use), and Litestar for now (the v3 migration is still pending).

Open questions for #9: whether the team wants a built-in admin (this pushes towards Django), and whether the server ever needs to run as more than one process (this pushes towards Postgres plus `LISTEN/NOTIFY`).
