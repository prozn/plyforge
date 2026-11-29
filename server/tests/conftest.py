"""The scenario-test harness.

The real server runs over the httpx ASGI transport against a real Postgres from
testcontainers. Alembic migrates the database once per session, and each test
runs inside a transaction that is rolled back afterwards. Time is controlled
through a fake clock.
"""

import inspect
import logging
import os
import re
import secrets
import subprocess
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http import HTTPStatus

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool
from testcontainers.community.postgres import PostgresContainer

from plyforge.app import create_app
from plyforge.db import Database, run_migrations
from plyforge.settings import Settings

CSRF = {"X-Plyforge-CSRF": "1"}
SETUP_LINK = re.compile(r"(?P<link>\S+/setup\?token=\S+)")


def _docker_host() -> str | None:
    """Find the daemon socket when only a docker context (rootless) names it."""
    if "DOCKER_HOST" in os.environ:
        return os.environ["DOCKER_HOST"]
    result = subprocess.run(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],  # noqa: S607  # resolved from PATH like any docker CLI call
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() or None


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Run every async test under anyio without marking each one."""
    for item in items:
        if isinstance(item, pytest.Function) and inspect.iscoroutinefunction(item.function):
            item.add_marker(pytest.mark.anyio)


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    if host := _docker_host():
        os.environ["DOCKER_HOST"] = host
    with PostgresContainer("postgres:18", driver="psycopg") as postgres:
        url = postgres.get_connection_url()
        run_migrations(url)
        yield url


class FakeClock:
    def __init__(self) -> None:
        self._now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        self._now += delta


@dataclass
class Instance:
    """A running server as a browser would see it."""

    client: httpx.AsyncClient
    clock: FakeClock
    caplog: pytest.LogCaptureFixture

    def setup_link(self) -> str:
        """The most recent setup link the server printed to its log."""
        records = [*self.caplog.get_records("setup"), *self.caplog.records]
        links = [m["link"] for r in records if (m := SETUP_LINK.search(r.getMessage()))]
        assert links, "the server printed no setup link"
        return links[-1]

    def setup_token(self) -> str:
        return httpx.URL(self.setup_link()).params["token"]

    async def create_first_admin(self, username: str = "ada") -> str:
        """Create the first admin through the setup link; returns their password."""
        password = secrets.token_urlsafe()
        response = await self.client.post(
            "/auth/setup",
            json={"token": self.setup_token(), "username": username, "password": password},
        )
        assert response.status_code == HTTPStatus.CREATED, response.text
        return password


@pytest.fixture
async def connection(database_url: str) -> AsyncGenerator[AsyncConnection]:
    """One connection per test, inside a transaction that is always rolled back."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()
    await engine.dispose()


StartInstance = Callable[..., AbstractAsyncContextManager[Instance]]


@pytest.fixture
def start_instance(
    connection: AsyncConnection, database_url: str, caplog: pytest.LogCaptureFixture
) -> StartInstance:
    """Start an instance. Starting it again in the same test models a restart."""
    caplog.set_level(logging.INFO, logger="plyforge")
    clock = FakeClock()

    @asynccontextmanager
    async def start(url: str = "http://plyforge.test") -> AsyncGenerator[Instance]:
        settings = Settings(url=url, database_url=database_url)
        app = create_app(settings, database=Database(connection), clock=clock, migrate=False)
        async with (
            LifespanManager(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=url, headers=CSRF
            ) as client,
        ):
            yield Instance(client=client, clock=clock, caplog=caplog)

    return start


@pytest.fixture
async def instance(start_instance: StartInstance) -> AsyncGenerator[Instance]:
    async with start_instance() as running:
        yield running
