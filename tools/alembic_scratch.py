"""Run an Alembic command against a throwaway, fully migrated Postgres.

    uv run python tools/alembic_scratch.py check
    uv run python tools/alembic_scratch.py revision --autogenerate -m "add engines"

`check` is the `just ci` step that fails when the models and migrations differ.
"""

import os
import subprocess
import sys

from alembic.config import main as alembic_main
from testcontainers.community.postgres import PostgresContainer

from plyforge.db import run_migrations


def _docker_host() -> None:
    if "DOCKER_HOST" in os.environ:
        return
    result = subprocess.run(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],  # noqa: S607  # resolved from PATH like any docker CLI call
        capture_output=True,
        text=True,
        check=False,
    )
    if host := result.stdout.strip():
        os.environ["DOCKER_HOST"] = host


def main() -> None:
    _docker_host()
    with PostgresContainer("postgres:18", driver="psycopg") as postgres:
        url = postgres.get_connection_url()
        run_migrations(url)
        os.environ["DATABASE_URL"] = url
        alembic_main(["-c", "server/alembic.ini", *sys.argv[1:]])


if __name__ == "__main__":
    main()
