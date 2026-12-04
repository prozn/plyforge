"""Migrations, and sessions on the one rolled-back connection every scenario test shares."""

from typing import TYPE_CHECKING

import anyio
from alembic import command
from sqlalchemy import text

from plyforge.db import Database, alembic_config, run_migrations

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection


async def test_sessions_on_one_connection_take_turns(connection: AsyncConnection) -> None:
    """Two requests at once, as a worker's report beside its next call: the second
    session waits, so neither's savepoint is released under it."""
    database = Database(connection)
    finished: list[int] = []

    async def request(number: int) -> None:
        async with database.session() as session:
            await session.execute(text("SELECT 1"))
            await anyio.sleep(0.01)  # the other request starts meanwhile
            await session.commit()
            finished.append(number)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(request, 1)
        tasks.start_soon(request, 2)

    assert sorted(finished) == [1, 2]


async def test_a_task_may_open_a_session_inside_its_own(connection: AsyncConnection) -> None:
    """As a request's dependency checks a credential in a session of its own."""
    database = Database(connection)

    async with database.session() as outer:
        async with database.session() as inner:
            await inner.execute(text("SELECT 1"))
            await inner.commit()
        await outer.execute(text("SELECT 1"))
        await outer.commit()


async def test_an_existing_instance_upgrades_to_the_latest_schema(empty_database: str) -> None:
    """An instance from early on catches up in one run, through the revisions that add
    an enum value and those that then use it. A fresh database can't show this:
    Postgres lets a transaction use an enum value it added only when the same
    transaction created the type. 0002 creates the first enum types."""
    await anyio.to_thread.run_sync(command.upgrade, alembic_config(empty_database), "0002")

    await anyio.to_thread.run_sync(run_migrations, empty_database)
