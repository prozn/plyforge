"""`plyforge backup` and `plyforge restore`: one archive of the database and `/data`,
written to standard output and read back from standard input, as an admin runs them
with `docker compose exec` and `docker compose run`.

The command runs as a real process. `pg_dump` and `pg_restore` are the real tools,
run inside the tests' Postgres container (`pg_tools`).
"""

import os
import subprocess
import sys
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from test_pgns import pgn_of, saving_test, upload

from conftest import drawn_pairs, raw_worker
from plyforge.db import Database, run_migrations

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import NewDatabase, StartInstance

# Marked here, not only by conftest, so anyio keeps the parametrized cases.
pytestmark = pytest.mark.anyio

PLYFORGE = Path(sys.executable).parent / "plyforge"


async def plyforge(
    *args: str, database_url: str, data_dir: Path, pg_tools: Path, stdin: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    """Run the `plyforge` command against an instance's database and `/data`."""
    env = {
        **os.environ,
        "PLYFORGE_URL": "http://plyforge.test",
        "PLYFORGE_DATABASE_URL": database_url,
        "PLYFORGE_DATA_DIR": str(data_dir),
        "PLYFORGE_PG_BIN_DIR": str(pg_tools),
    }
    command = [str(PLYFORGE), *args]
    return await anyio.to_thread.run_sync(
        lambda: subprocess.run(  # noqa: S603  # the test's own command
            command, input=stdin, capture_output=True, env=env, check=False
        )
    )


async def _migrated(new_database: NewDatabase) -> str:
    url = await new_database()
    await anyio.to_thread.run_sync(run_migrations, url)
    return url


@pytest.mark.parametrize("pgns", [True, False], ids=["whole", "no PGNs"])
async def test_a_backup_brings_a_whole_instance_back_in_place_of_another(
    start_instance: StartInstance,
    new_database: NewDatabase,
    pg_tools: Path,
    stub_engine: StubEngineRepo,
    pgns: bool,
) -> None:
    """Moving an instance to a new host, where a fresh one was started first: the test,
    its PGNs (or, from `--no-pgns`, that they are gone) and the admin's session come back.
    Engine mirrors aren't in the archive; a new test clones them again."""
    source, target = await _migrated(new_database), await _migrated(new_database)
    async with start_instance(database=Database.connect(source), database_url=source) as old:
        test_id = await saving_test(old, stub_engine)
        token = (await old.new_worker_token())["token"]
        async with raw_worker(old, token, threads=1) as worker:
            batch = await worker.request_batch()
            assert batch is not None
            await worker.report(batch["id"], **drawn_pairs("0", 1))
            await upload(worker, batch["id"], body := pgn_of(1, 2))
        before = (await old.client.get(f"/api/v1/tests/{test_id}")).json()
        cookies = dict(old.client.cookies)
    source_data = old.data_dir
    restored_data = source_data.parent / "restored"
    async with start_instance(
        database=Database.connect(target), database_url=target, data_dir=restored_data
    ):
        pass  # the fresh instance on the new host
    (restored_data / "books" / "stray.epd").parent.mkdir(parents=True, exist_ok=True)
    (restored_data / "books" / "stray.epd").write_text("not from the backup")

    backup = await plyforge(
        "backup",
        *([] if pgns else ["--no-pgns"]),
        database_url=source,
        data_dir=source_data,
        pg_tools=pg_tools,
    )
    assert backup.returncode == 0, backup.stderr.decode()
    restore = await plyforge(
        "restore",
        database_url=target,
        data_dir=restored_data,
        pg_tools=pg_tools,
        stdin=backup.stdout,
    )
    assert restore.returncode == 0, restore.stderr.decode()

    async with start_instance(
        database=Database.connect(target), database_url=target, data_dir=restored_data
    ) as new:
        new.client.cookies.update(cookies)
        after = (await new.client.get(f"/api/v1/tests/{test_id}")).json()
        download = await new.client.get(f"/api/v1/tests/{test_id}/pgn.gz")
        another = await new.create_test("stub", dev_ref="patch", base_ref="main")

    assert not (restored_data / "books" / "stray.epd").exists()
    assert another["id"] != test_id
    if pgns:
        assert after == before
        assert download.content == body
    else:
        assert after == {**before, "pgns": {"games": 0, "bytes": 0, "deleted": True}}
        assert (download.status_code, download.json()["type"]) == (
            HTTPStatus.GONE,
            "pgns-deleted",
        )


async def test_restoring_a_backup_from_a_newer_plyforge_changes_nothing(
    new_database: NewDatabase, pg_tools: Path, tmp_path: Path
) -> None:
    """This code can't migrate the archive's schema, or run on it: the instance it
    would replace stays as it was."""
    source, target = await _migrated(new_database), await _migrated(new_database)
    engine = create_async_engine(source, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE alembic_version SET version_num = '9999_future'"))
    await engine.dispose()
    (tmp_path / "data").mkdir()
    kept = tmp_path / "target" / "books" / "kept.epd"
    kept.parent.mkdir(parents=True)
    kept.write_text("still here")
    backup = await plyforge(
        "backup", database_url=source, data_dir=tmp_path / "data", pg_tools=pg_tools
    )
    assert backup.returncode == 0, backup.stderr.decode()

    restore = await plyforge(
        "restore",
        database_url=target,
        data_dir=tmp_path / "target",
        pg_tools=pg_tools,
        stdin=backup.stdout,
    )

    assert restore.returncode != 0
    assert b"newer version of Plyforge" in restore.stderr
    assert kept.read_text() == "still here"
    engine = create_async_engine(target, poolclass=NullPool)
    async with engine.connect() as connection:
        revision = (
            await connection.execute(text("SELECT version_num FROM alembic_version"))
        ).scalar()
    await engine.dispose()
    assert revision != "9999_future"
