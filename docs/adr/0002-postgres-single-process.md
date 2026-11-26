# Postgres from the start, but one server process with in-memory broadcast

Plyforge stores its data in Postgres (SQLAlchemy 2 + Alembic + psycopg 3) from day one, even though v1 deliberately runs a single uvicorn process and broadcasts live updates to SSE clients in memory, behind a small publish/subscribe interface. We chose Postgres over the research's SQLite recommendation, but not for multi-process fan-out. We rejected multiple processes and `LISTEN/NOTIFY` to avoid overbuilding: one process easily covers a small team's tens to low hundreds of workers.

## Considered Options

- **SQLite (WAL)**: the research recommendation. It would remove a container and is enough for the write load, but we preferred Postgres from the start.
- **`LISTEN/NOTIFY` fan-out across processes**: nearly free with Postgres, but it adds moving parts for scaling that small teams won't need.

## Consequences

- Running more than one server process would break live updates. If a team ever outgrows one process, add Postgres fan-out behind the same publish/subscribe interface.
- The compose file runs two services: the app and Postgres.

Decision: [Choose the tech stack](https://github.com/prozn/plyforge/issues/9).
