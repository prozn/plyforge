"""Upgrading an instance: the schema migrates at startup, after a dump of the database
it had, and never runs older code on a newer schema."""

import os
import subprocess
from typing import TYPE_CHECKING

import anyio
import pytest
from alembic import command
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from plyforge.db import Database, alembic_config

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import NewDatabase, StartInstance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

# A revision before the latest, which every later schema migrates from.
OLDER = "0039"


async def _execute(url: str, *statements: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def test_an_instance_refuses_a_schema_newer_than_its_own(
    start_instance: StartInstance, own_database: str, pg_tools: Path
) -> None:
    """A newer Plyforge migrated this database, to a revision this code has never heard
    of: running would put old code on new data."""
    await _execute(own_database, "UPDATE alembic_version SET version_num = '9999_from_the_future'")

    with pytest.raises(RuntimeError, match="newer version of Plyforge"):
        async with start_instance(
            database=Database.connect(own_database),
            database_url=own_database,
            pg_bin_dir=pg_tools,
            migrate=True,
        ):
            pass


async def _revision(url: str) -> str | None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return (
                await connection.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar()
    finally:
        await engine.dispose()


def _pg_restore(pg_tools: Path, dump: Path, url: str) -> None:
    """Restore a custom-format dump into the database at `url`, as an admin would."""
    target = make_url(url)
    libpq = f"postgresql://{target.username}@{target.host}:{target.port}/{target.database}"
    with dump.open("rb") as stdin:
        subprocess.run(  # noqa: S603  # the test's own tool and files
            [pg_tools / "pg_restore", "--no-owner", "--exit-on-error", f"--dbname={libpq}"],
            stdin=stdin,
            env={**os.environ, "PGPASSWORD": target.password or ""},
            check=True,
        )


async def test_an_instance_dumps_its_database_before_migrating_it(
    start_instance: StartInstance, new_database: NewDatabase, pg_tools: Path, tmp_path: Path
) -> None:
    """The dump holds the database as it was, so a bad upgrade can be undone."""
    url = await new_database()
    await anyio.to_thread.run_sync(command.upgrade, alembic_config(url), OLDER)

    async with start_instance(
        database=Database.connect(url), database_url=url, pg_bin_dir=pg_tools, migrate=True
    ):
        pass

    dumps = sorted((tmp_path / "data" / "pre-migration").iterdir())
    assert [dump.name for dump in dumps] == [f"20260101T120000Z-{OLDER}.dump"]
    restored = await new_database()
    await anyio.to_thread.run_sync(_pg_restore, pg_tools, dumps[0], restored)
    assert await _revision(restored) == OLDER
    assert await _revision(url) != OLDER


@pytest.mark.parametrize("migrated", [False, True], ids=["fresh", "up to date"])
async def test_an_instance_with_nothing_to_migrate_takes_no_dump(
    start_instance: StartInstance,
    empty_database: str,
    pg_tools: Path,
    tmp_path: Path,
    migrated: bool,
) -> None:
    """Restarts stay quick, and a first start has nothing to keep."""
    if migrated:
        await anyio.to_thread.run_sync(command.upgrade, alembic_config(empty_database), "head")

    async with start_instance(
        database=Database.connect(empty_database),
        database_url=empty_database,
        pg_bin_dir=pg_tools,
        migrate=True,
    ):
        pass

    assert not (tmp_path / "data" / "pre-migration").exists()


async def test_an_instance_keeps_its_last_three_dumps(
    start_instance: StartInstance, empty_database: str, pg_tools: Path, tmp_path: Path
) -> None:
    """Three earlier upgrades left their dumps; the fourth leaves the newest three."""
    folder = tmp_path / "data" / "pre-migration"
    folder.mkdir(parents=True)
    earlier = [
        "20250101T000000Z-0036.dump",
        "20250201T000000Z-0037.dump",
        "20250301T000000Z-0038.dump",
    ]
    for name in earlier:
        (folder / name).write_bytes(b"PGDMP")
    await anyio.to_thread.run_sync(command.upgrade, alembic_config(empty_database), OLDER)

    async with start_instance(
        database=Database.connect(empty_database),
        database_url=empty_database,
        pg_bin_dir=pg_tools,
        migrate=True,
    ):
        pass

    assert sorted(path.name for path in folder.iterdir()) == [
        *earlier[1:],
        f"20260101T120000Z-{OLDER}.dump",
    ]


async def test_an_instance_whose_dump_fails_leaves_its_schema_alone(
    start_instance: StartInstance, empty_database: str, tmp_path: Path
) -> None:
    """Without the dump there would be no way back, so nothing is migrated."""
    failing = tmp_path / "failing-tools"
    failing.mkdir()
    (failing / "pg_dump").write_text("#!/bin/sh\necho 'pg_dump: error: out of disk' >&2\nexit 1\n")
    (failing / "pg_dump").chmod(0o755)
    await anyio.to_thread.run_sync(command.upgrade, alembic_config(empty_database), OLDER)

    with pytest.raises(RuntimeError, match=r"dumping it first failed.*out of disk"):
        async with start_instance(
            database=Database.connect(empty_database),
            database_url=empty_database,
            pg_bin_dir=failing,
            migrate=True,
        ):
            pass

    assert await _revision(empty_database) == OLDER
    assert list((tmp_path / "data" / "pre-migration").iterdir()) == []
