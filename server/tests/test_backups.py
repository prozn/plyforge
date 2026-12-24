"""`plyforge backup` and `plyforge restore`: one archive of the database and `/data`,
written to standard output and read back from standard input, as an admin runs them
with `docker compose exec` and `docker compose run`.

The command runs as a real process. `pg_dump` and `pg_restore` are the real tools,
run inside the tests' Postgres container (`pg_tools`).
"""

import os
import subprocess
import sys
import uuid
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from test_datagen_controls import act, happened, view
from test_datagen_runs import (
    THREE_GAMES,
    create_run,
    download,
    lease,
    send_chunk,
    set_up_datagen,
)
from test_pgns import pgn_of, saving_test, upload

from conftest import drawn_pairs, raw_worker, worker_client
from plyforge.db import Database, run_migrations
from plyforge.workers import LEASE

if TYPE_CHECKING:
    from stub_engine import StubEngineRepo

    from conftest import NewDatabase, StartInstance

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


@pytest.mark.parametrize("kept", [False, True], ids=["default", "with Training data"])
async def test_a_backup_holds_training_data_only_if_asked_and_a_restore_marks_what_is_gone(
    start_instance: StartInstance,
    new_database: NewDatabase,
    pg_tools: Path,
    stub_engine: StubEngineRepo,
    kept: bool,
) -> None:
    """Restored over itself, as when going back to an earlier point in time. Every run keeps
    its record. Without its Training data, one that was still going is cancelled, as its
    counts are of positions that are gone, and one that had none yet carries on. The worker
    that was playing sends its next Chunk after the restore, once its lease ran out while the
    instance was down."""
    url = await _migrated(new_database)
    async with start_instance(database=Database.connect(url), database_url=url) as old:
        await set_up_datagen(old, stub_engine)
        token, worker_id = (await old.new_worker_token())["token"], uuid.uuid4()
        async with raw_worker(old, token, threads=2, worker_id=worker_id) as worker:
            ended = await create_run(old.client, games_per_chunk=3)
            await send_chunk(worker, await lease(worker), 0, THREE_GAMES)
            await act(old.client, ended, "finish")
            going = await create_run(old.client, games_per_chunk=3)
            playing = await lease(worker)
            await send_chunk(worker, playing, 0, THREE_GAMES)
        fresh = await create_run(old.client)
        runs = [ended, going, fresh]
        before = [await view(old, run) for run in runs]
        begun = await download(old, going)
        cookies = dict(old.client.cookies)

    backup = await plyforge(
        "backup",
        *(["--with-training-data"] if kept else []),
        database_url=url,
        data_dir=old.data_dir,
        pg_tools=pg_tools,
    )
    assert backup.returncode == 0, backup.stderr.decode()
    restore = await plyforge(
        "restore", database_url=url, data_dir=old.data_dir, pg_tools=pg_tools, stdin=backup.stdout
    )
    assert restore.returncode == 0, restore.stderr.decode()

    old.clock.advance(LEASE + timedelta(minutes=1))
    async with start_instance(database=Database.connect(url), database_url=url) as new:
        new.client.cookies.update(cookies)
        after = [await view(new, run) for run in runs]
        downloads = [await download(new, run) for run in (ended, going)]
        resumed = await download(new, going, range="bytes=50-", if_range=begun.headers["etag"])
        histories = [await happened(new, run) for run in (ended, going)]
        async with worker_client(new, token, worker_id) as client:
            late = await client.put(f"/worker/batch/{playing['id']}/chunks/1", content=THREE_GAMES)
        settled = await view(new, going)

    if kept:
        assert after == before
        assert [each.content for each in downloads] == [THREE_GAMES] * 2
        # Chunks accepted since the backup may come back in another order, so a copy begun
        # before the restore starts again.
        assert (resumed.status_code, resumed.content) == (HTTPStatus.OK, THREE_GAMES)
        assert (late.status_code, settled["chunks"]) == (HTTPStatus.OK, 2)
        return
    assert (late.status_code, settled) == (HTTPStatus.GONE, after[1])
    gone = {"data_bytes": 0, "data_deleted": True, "actions": []}
    stopped = {"state": "cancelled", "workers": 0, "eta_seconds": None}
    cancelled_at = after[1]["finished_at"]
    assert cancelled_at is not None
    assert after == [
        {**before[0], **gone},
        {**before[1], **gone, **stopped, "finished_at": cancelled_at},
        before[2],
    ]
    assert [(each.status_code, each.json()["type"]) for each in downloads] == [
        (HTTPStatus.GONE, "training-data-deleted")
    ] * 2
    deleted = ("training_data_deleted", None, {"bytes": len(THREE_GAMES)})
    assert histories[0][-1] == deleted
    assert histories[1][-2:] == [
        ("cancelled", None, {"reason": "training_data_not_restored"}),
        deleted,
    ]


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
