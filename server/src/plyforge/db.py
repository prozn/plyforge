import logging
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import anyio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

logger = logging.getLogger(__name__)


class Database:
    """Hands out sessions bound to an engine, or to one connection in tests.

    Bound to a connection that is already inside a transaction, every session
    works in a savepoint, so the caller can roll everything back.
    """

    def __init__(self, bind: AsyncEngine | AsyncConnection) -> None:
        self._bind = bind
        self._sessions = async_sessionmaker(
            bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

    @classmethod
    def connect(cls, url: str) -> Database:
        """Every transaction reads committed rows, whatever the server's default: checks
        made under a row lock, such as what uses a Book about to be deleted, rely on each
        statement seeing what other transactions committed while it waited."""
        return cls(create_async_engine(url, pool_pre_ping=True, isolation_level="READ COMMITTED"))

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession]:
        async with self._sessions() as session:
            yield session

    async def ping(self) -> None:
        async with self.session() as session:
            await session.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        if isinstance(self._bind, AsyncEngine):
            await self._bind.dispose()


async def wait_for_database(database: Database) -> None:
    """Retry until the database answers, so the app can start before Postgres.

    It never gives up on its own: the caller bounds it with a cancel scope.
    """
    while True:
        try:
            await database.ping()
        except Exception as error:  # any failure to connect means "not yet"
            logger.info("Waiting for the database: %s", error)
            await anyio.sleep(1)
        else:
            return


def alembic_config(url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", "plyforge:migrations")
    config.set_main_option("sqlalchemy.url", url)
    return config


def run_migrations(url: str) -> None:
    """Bring the schema up to date. Blocking: call it outside the event loop."""
    command.upgrade(alembic_config(url), "head")
