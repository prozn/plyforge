"""A throwaway Postgres in Docker, migrated to the latest schema."""

import os
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from docker.errors import APIError
from testcontainers.community.postgres import PostgresContainer

from plyforge.db import run_migrations

if TYPE_CHECKING:
    from collections.abc import Callable, Generator


# Docker takes the next port in its range on each start, so a few tries get past a busy run.
START_ATTEMPTS = 20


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


@dataclass(frozen=True)
class ScratchPostgres:
    """A running Postgres: the URL of its migrated database, and its container's ID,
    where `pg_in_container.py` runs the client tools."""

    url: str
    container: str


def started(new_container: Callable[[], PostgresContainer]) -> PostgresContainer:
    """A container from `new_container`, running. Docker picks its host port, and that of
    testcontainers' own helper, without checking for connections already using it, so a
    start that fails on a port in use is tried again on the next one."""
    for _ in range(START_ATTEMPTS - 1):
        container = new_container()
        try:
            return container.start()
        except APIError as error:
            container.stop()
            if "address already in use" not in str(error):
                raise
    return new_container().start()


@contextmanager
def scratch_postgres() -> Generator[ScratchPostgres]:
    """Start Postgres, migrate its database to head and yield it."""
    _use_docker_context()
    postgres = started(lambda: PostgresContainer("postgres:18", driver="psycopg"))
    try:
        url = postgres.get_connection_url()
        run_migrations(url)
        yield ScratchPostgres(url, postgres.get_wrapped_container().id)
    finally:
        postgres.stop()


@contextmanager
def migrated_postgres() -> Generator[str]:
    """Start Postgres, migrate it to head and yield its URL."""
    with scratch_postgres() as postgres:
        yield postgres.url
