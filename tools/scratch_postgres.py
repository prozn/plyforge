"""A throwaway Postgres in Docker, migrated to the latest schema."""

import os
import subprocess
from contextlib import contextmanager
from typing import TYPE_CHECKING

from testcontainers.community.postgres import PostgresContainer

from plyforge.db import run_migrations

if TYPE_CHECKING:
    from collections.abc import Generator


def _use_docker_context() -> None:
    """Point testcontainers at the daemon when only a docker context (rootless) names it."""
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


@contextmanager
def migrated_postgres() -> Generator[str]:
    """Start Postgres, migrate it to head and yield its URL."""
    _use_docker_context()
    with PostgresContainer("postgres:18", driver="psycopg") as postgres:
        url = postgres.get_connection_url()
        run_migrations(url)
        yield url
