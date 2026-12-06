"""Migrations, and sessions on the one rolled-back connection every scenario test shares."""

import json
from typing import TYPE_CHECKING

import anyio
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from plyforge.builds import BuildSnapshot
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


async def test_0033_renames_make_args_in_profiles_and_snapshots(empty_database: str) -> None:
    """0033 renames a Build profile's `make_args` and the key in each side's stored Build
    snapshot, which then still loads."""
    await anyio.to_thread.run_sync(command.upgrade, alembic_config(empty_database), "0032")
    snapshot = {
        "build_dir": "src",
        "make_args": ["TUNE=1"],
        "compilers": [{"compiler": "gcc"}],
        "cpu_flags": [],
        "oses": [],
    }
    engine = create_async_engine(empty_database, poolclass=NullPool)
    async with engine.begin() as connection:
        for statement in (
            "INSERT INTO users (id, username, github_id, status, role, created_at) "
            "VALUES (1, 'alice', 1, 'active', 'admin', now())",
            "INSERT INTO engines (id, slug, name, repo_url, default_base_ref, created_by_id, "
            "created_at) VALUES (1, 'stub', 'Stub', 'https://example.com/stub', 'main', 1, now())",
            "INSERT INTO build_profiles (id, engine_id, name, build_dir, is_default, make_args) "
            "VALUES (1, 1, 'default', 'src', true, ARRAY['TUNE=1'])",
        ):
            await connection.execute(text(statement))
        await connection.execute(
            text(
                "INSERT INTO tests (type, state, author_id, created_at, tc, opening_seed, "
                "dev_engine_id, dev_profile_id, dev_profile_name, dev_repo_url, dev_ref, dev_sha, "
                "dev_build, base_engine_id, base_profile_id, base_profile_name, base_repo_url, "
                "base_ref, base_sha, base_build) VALUES ('fixed_games', 'pending', 1, now(), "
                "'10+0.1', 1, 1, 1, 'default', 'https://example.com/stub', 'main', :sha, "
                "CAST(:build AS jsonb), 1, 1, 'default', 'https://example.com/stub', 'main', "
                ":sha, CAST(:build AS jsonb))"
            ),
            {"sha": "0" * 40, "build": json.dumps(snapshot)},
        )

    await anyio.to_thread.run_sync(run_migrations, empty_database)

    async with engine.connect() as connection:
        profile = (
            await connection.execute(text("SELECT make_variables FROM build_profiles"))
        ).one()
        builds = (await connection.execute(text("SELECT dev_build, base_build FROM tests"))).one()
    await engine.dispose()
    assert profile.make_variables == ["TUNE=1"]
    for build in builds:
        assert "make_args" not in build
        assert BuildSnapshot.stored(build).make_variables == ("TUNE=1",)
