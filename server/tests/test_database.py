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


async def test_0040_keeps_each_earlier_tests_settings_as_its_clones_compared_them(
    empty_database: str,
) -> None:
    """0040 rebuilds each test's settings as created from its columns: only the ones its
    stack resolved, no Book or adjudication as before them, and an edited priority from
    its History, or left out without one there. A test from before the stack gets none."""
    await anyio.to_thread.run_sync(command.upgrade, alembic_config(empty_database), "0039")
    sources = {
        "tc": "instance",
        "games": "instance",
        "priority": "edited",
        "throughput": "edited",
        "dev.threads": "instance",
        "base.threads": "instance",
    }
    spsa_sources = {"tc": "instance", "iterations": "override", "spsa_gamma": "instance"}
    spsa_sources |= {"parameters": "override", "dev.threads": "instance"}
    stored_parameter = {
        "name": "Depth",
        "kind": "int",
        "start": 6,
        "minimum": 1,
        "maximum": 12,
        "c_end": 1,
        "r_end": 0.5,
    }
    book = {"sha256": "b" * 64, "name": "book.epd", "format": "epd", "positions": 1}
    engine = create_async_engine(empty_database, poolclass=NullPool)
    async with engine.begin() as connection:
        for statement in (
            "INSERT INTO users (id, username, github_id, status, role, created_at) "
            "VALUES (1, 'alice', 1, 'active', 'admin', now())",
            "INSERT INTO engines (id, slug, name, repo_url, default_base_ref, created_by_id, "
            "created_at) VALUES (1, 'stub', 'Stub', 'https://example.com/stub', 'main', 1, now())",
            "INSERT INTO build_profiles (id, engine_id, name, build_dir, is_default) "
            "VALUES (1, 1, 'default', 'src', true)",
            "INSERT INTO audit_entries (at, actor_id, action, subject_type, subject_id, "
            "details, in_log) VALUES (now(), 1, 'test.created', 'test', '1', "
            """'{"priority": 0, "title": "Old"}', false)""",
        ):
            await connection.execute(text(statement))
        tests = (
            (1, "fixed_games", sources, None),
            (2, "fixed_games", {}, None),
            (3, "spsa", spsa_sources, None),
            (4, "sprt", {"elo1": "engine", "base.ref": "override"}, json.dumps(book)),
        )
        for test_id, test_type, stored, stored_book in tests:
            await connection.execute(
                text(
                    "INSERT INTO tests (id, type, state, author_id, created_at, tc, pairs, "
                    "opening_seed, priority, throughput, dev_threads, base_threads, elo1, book, "
                    "setting_sources, dev_engine_id, dev_profile_id, dev_profile_name, "
                    "dev_repo_url, dev_ref, dev_sha, dev_build, base_engine_id, base_profile_id, "
                    "base_profile_name, base_repo_url, base_ref, base_sha, base_build) VALUES "
                    "(:id, :type, 'pending', 1, now(), '10+0.1', 50, 1, 5, 300, 2, 1, 3, "
                    "CAST(:book AS jsonb), CAST(:sources AS jsonb), 1, 1, 'default', "
                    "'https://example.com/stub', 'patch', :sha, '{}', 1, 1, 'default', "
                    "'https://example.com/stub', 'v2', :sha, '{}')"
                ),
                {
                    "id": test_id,
                    "type": test_type,
                    "book": stored_book,
                    "sources": json.dumps(stored),
                    "sha": "0" * 40,
                },
            )
        await connection.execute(
            text(
                "INSERT INTO spsa_states (test_id, parameters, alpha, gamma, a_ratio, a_offset, "
                "pairs_per_perturbation, theta) VALUES (3, CAST(:parameters AS jsonb), 0.602, "
                "0.101, 0.1, 5, NULL, ARRAY[6.0])"
            ),
            {"parameters": json.dumps([{**stored_parameter, "c": 1.5, "a": 0.25}])},
        )

    await anyio.to_thread.run_sync(run_migrations, empty_database)

    async with engine.connect() as connection:
        rows = await connection.execute(text("SELECT id, setting_values FROM tests"))
        values = {row.id: row.setting_values for row in rows}
    await engine.dispose()
    # Each side's settings as every row has them; the column defaults give no options.
    dev = {"profile": "default", "network": None, "threads": 2, "hash": None, "options": ""}
    base = {**dev, "threads": 1}
    sided = {f"dev.{name}": value for name, value in dev.items()}
    sided |= {f"base.{name}": value for name, value in base.items()}
    assert values[1] == {
        "tc": "10+0.1",
        "games": 100,
        # Its creation value, not the edited 5; the History has no throughput to go by.
        "priority": 0,
        "book": None,
        "save_pgns": False,
        "resign": None,
        "draw": None,
        **sided,
    }
    assert values[2] == {}
    # As a draft of its one configuration gives them, each parameter as its author did.
    assert values[3] == {
        "tc": "10+0.1",
        "iterations": 50,
        "spsa_gamma": 0.101,
        "parameters": [
            {
                "name": "Depth",
                "kind": "int",
                "start": 6,
                "min": 1,
                "max": 12,
                "c_end": 1,
                "r_end": 0.5,
            }
        ],
        "book": None,
        "save_pgns": False,
        "resign": None,
        "draw": None,
        **dev,
    }
    assert values[4] == {
        "elo1": 3,
        "book": "b" * 64,
        "save_pgns": False,
        "resign": None,
        "draw": None,
        "base.ref": "v2",
        **sided,
    }


async def test_0051_adds_up_the_positions_of_each_earlier_datagen_batch(
    empty_database: str,
) -> None:
    await anyio.to_thread.run_sync(command.upgrade, alembic_config(empty_database), "0050")
    engine = create_async_engine(empty_database, poolclass=NullPool)
    async with engine.begin() as connection:
        for statement in (
            # Leaves out the run and worker the rows name, which the migration never reads.
            "SET LOCAL session_replication_role = replica",
            "INSERT INTO datagen_batches (id, run_id, worker_id, chunks, chunks_accepted, "
            "lane_threads, created_at, lease_expires_at) "
            "SELECT id, 1, gen_random_uuid(), ARRAY[0, 1], 0, 2, now(), now() "
            "FROM generate_series(1, 3) AS id",
            'INSERT INTO datagen_chunks (run_id, "index", batch_id, positions, bytes, accepted_at) '
            "VALUES (1, 0, 1, 484, 1, now()), (1, 1, 1, 411, 1, now()), (1, 2, 2, 137, 1, now())",
        ):
            await connection.execute(text(statement))

    await anyio.to_thread.run_sync(run_migrations, empty_database)

    async with engine.connect() as connection:
        rows = await connection.execute(text("SELECT positions FROM datagen_batches ORDER BY id"))
        positions = list(rows.scalars())
    await engine.dispose()
    assert positions == [895, 137, 0]


async def test_0052_adds_up_what_each_earlier_tests_batches_reported(empty_database: str) -> None:
    """A test with no Batch keeps empty totals."""
    await anyio.to_thread.run_sync(command.upgrade, alembic_config(empty_database), "0051")
    engine = create_async_engine(empty_database, poolclass=NullPool)
    async with engine.begin() as connection:
        for statement in (
            "INSERT INTO users (id, username, github_id, status, role, created_at) "
            "VALUES (1, 'alice', 1, 'active', 'admin', now())",
            "INSERT INTO engines (id, slug, name, repo_url, default_base_ref, created_by_id, "
            "created_at) VALUES (1, 'stub', 'Stub', 'https://example.com/stub', 'main', 1, now())",
            "INSERT INTO build_profiles (id, engine_id, name, build_dir, is_default) "
            "VALUES (1, 1, 'default', 'src', true)",
            # Leaves out the workers the Batches name, which the migration never reads.
            "SET LOCAL session_replication_role = replica",
            "INSERT INTO tests (id, type, state, author_id, created_at, tc, opening_seed, "
            "dev_engine_id, dev_profile_id, dev_profile_name, dev_repo_url, dev_ref, dev_sha, "
            "dev_build, base_engine_id, base_profile_id, base_profile_name, base_repo_url, "
            "base_ref, base_sha, base_build) SELECT id, 'fixed_games', 'running', 1, now(), "
            "'10+0.1', 1, 1, 1, 'default', '', 'patch', '', '{}', 1, 1, 'default', '', 'main', "
            "'', '{}' FROM generate_series(1, 2) AS id",
            "INSERT INTO batches (test_id, worker_id, pair_start, pair_count, concurrency, "
            "lane_threads, created_at, lease_expires_at, pentanomial, wins, losses, draws, "
            "endings, built) SELECT 1, gen_random_uuid(), 0, 9, 1, 1, now(), now(), "
            "pentanomial::integer[], wins, losses, draws, endings::jsonb, built FROM (VALUES "
            """('{1,0,2,0,3}', 6, 2, 4, '{"normal": 11, "time_forfeit": 1}', true), """
            """('{0,1,0,1,0}', 1, 1, 2, '{"normal": 4}', false), """
            # More draws together than a 32-bit integer holds, as an SPRT with no maximum
            # may play.
            "('{0,0,1000000000,0,0}', 0, 0, 2000000000, '{}', false), "
            "('{0,0,1000000000,0,0}', 0, 0, 2000000000, '{}', false), "
            "('{0,0,0,0,0}', 0, 0, 0, '{}', false)"
            ") AS reports (pentanomial, wins, losses, draws, endings, built)",
        ):
            await connection.execute(text(statement))

    await anyio.to_thread.run_sync(run_migrations, empty_database)

    async with engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT reported_pentanomial, reported_wins, reported_losses, reported_draws, "
                "reported_endings, built FROM tests ORDER BY id"
            )
        )
        totals = [tuple(row) for row in rows]
    await engine.dispose()
    assert totals == [
        ([1, 1, 2_000_000_002, 1, 3], 7, 3, 4_000_000_006, {"normal": 15, "time_forfeit": 1}, True),
        ([0, 0, 0, 0, 0], 0, 0, 0, {}, False),
    ]
