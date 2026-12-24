"""Keeping an Instance's data safe: the schema upgrade at startup, after a dump of the
database it had, and whole-instance backups and restores.

`pg_dump` and `pg_restore` come from `Settings.pg_bin_dir`, or PATH. The image ships the
client tools of the bundled Postgres's major version, so they work with an external
database too, as long as its major version is no newer.
"""

import json
import logging
import os
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from importlib.metadata import version
from io import BytesIO
from typing import IO, TYPE_CHECKING

import anyio
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, create_engine, make_url, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from plyforge import models, pgns, training_data
from plyforge.db import Database, alembic_config, run_migrations, wait_for_database
from plyforge.pgns import PgnStore
from plyforge.training_data import TRAINING_DATA, TrainingDataStore

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

    from plyforge.settings import Settings

logger = logging.getLogger(__name__)

# The dumps taken before migrations, under the instance's `/data`, and how many are kept.
PRE_MIGRATION = "pre-migration"
KEEP_PRE_MIGRATION = 3


# A backup archive's members, in this order: the manifest, the database dump, then
# the instance's `/data` under `data/`.
MANIFEST = "manifest.json"
DUMP = "db.dump"
DATA = "data"
ARCHIVE_FORMAT = 1
# What a backup leaves out of `/data`: Engine mirrors, which are cloned again when they
# are next needed, and the dumps taken before migrations.
LEFT_OUT = frozenset({"mirrors", PRE_MIGRATION})
PGNS = "pgns"
# Where a restore unpacks `/data` before it replaces the instance's.
RESTORING = ".restoring"
# Who made a schema this code doesn't know.
_NEWER = "a newer version of Plyforge"


class CannotUpgrade(RuntimeError):
    """The schema can't safely be brought up to date: the instance must not start."""


class CannotRestore(RuntimeError):
    """The archive can't be restored. Nothing was changed."""


class PgToolFailed(RuntimeError):
    """`pg_dump` or `pg_restore` failed, or couldn't be run."""


class PgTools:
    """`pg_dump` and `pg_restore` for the instance's database. Its password goes in the
    environment rather than on a command line other users can read."""

    def __init__(self, settings: Settings) -> None:
        self._bin_dir = settings.pg_bin_dir
        url = make_url(settings.database_url)
        # `URL.set(password=None)` would keep the password: build the URL without it.
        self._conninfo = URL.create(
            "postgresql",
            username=url.username,
            host=url.host,
            port=url.port,
            database=url.database,
            query=url.query,
        ).render_as_string()
        self._env = {**os.environ}
        if url.password is not None:
            self._env["PGPASSWORD"] = str(url.password)

    def dump(self, out: IO[bytes]) -> None:
        """Write the database to `out`, in pg_dump's custom format."""
        self._run("pg_dump", ["--format=custom"], stdin=None, stdout=out)

    def restore(self, dump: IO[bytes]) -> None:
        """Load a custom-format dump into the database, which must have an empty schema.
        Owners and grants are left out: the target's role may be another one."""
        args = ["--no-owner", "--no-privileges", "--exit-on-error", "--single-transaction"]
        self._run("pg_restore", args, stdin=dump, stdout=None)

    def _run(
        self, tool: str, args: list[str], *, stdin: IO[bytes] | None, stdout: IO[bytes] | None
    ) -> None:
        program = str(self._bin_dir / tool) if self._bin_dir is not None else tool
        try:
            result = subprocess.run(  # noqa: S603  # the tool and its arguments are ours
                [program, *args, f"--dbname={self._conninfo}"],
                stdin=stdin,
                stdout=stdout,
                stderr=subprocess.PIPE,
                env=self._env,
                check=False,
            )
        except OSError as error:
            raise PgToolFailed(f"Could not run {program}: {error}") from error
        if result.returncode != 0:
            message = result.stderr.decode(errors="replace").strip()
            raise PgToolFailed(f"{tool} failed: {message}")


def schema_revision(url: str) -> str | None:
    """The database's Alembic revision, or None when it has no schema yet."""
    engine = create_engine(url, poolclass=NullPool)
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()


def _migrations(url: str) -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config(url))


def head_revision(url: str) -> str | None:
    """The schema revision this code migrates to."""
    return _migrations(url).get_current_head()


def known_revisions(url: str) -> set[str]:
    return {revision.revision for revision in _migrations(url).walk_revisions()}


def upgrade(settings: Settings, now: datetime) -> None:
    """Bring the schema up to date, refusing one a newer Plyforge migrated. When there
    is anything to migrate, the database is dumped first to `/data/pre-migration`.
    Blocking: call it outside the event loop."""
    url = settings.database_url
    revision = schema_revision(url)
    if revision == head_revision(url):
        return
    if revision is not None:
        if revision not in known_revisions(url):
            raise CannotUpgrade(
                f"The database is at schema revision {revision}, which {_NEWER} created. "
                "Run that version, or restore a backup taken before it."
            )
        _dump_before_migrating(settings, revision, now)
    run_migrations(url)


def _dump_before_migrating(settings: Settings, revision: str, now: datetime) -> None:
    directory = settings.data_dir / PRE_MIGRATION
    target = directory / f"{now:%Y%m%dT%H%M%SZ}-{revision}.dump"
    partial = target.with_name(f"{target.name}.partial")
    logger.info("Dumping the database to %s before migrating it", target)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with partial.open("wb") as out:
            PgTools(settings).dump(out)
    except (PgToolFailed, OSError) as error:
        partial.unlink(missing_ok=True)
        raise CannotUpgrade(
            f"The database was not migrated, because dumping it first failed. {error}"
        ) from error
    partial.replace(target)
    # Named by time, so they sort oldest first.
    for old in sorted(directory.glob("*.dump"))[:-KEEP_PRE_MIGRATION]:
        old.unlink()


def backup(
    settings: Settings,
    out: IO[bytes],
    now: datetime,
    *,
    with_pgns: bool = True,
    with_training_data: bool = False,
) -> None:
    """Write one tar archive of the instance to `out`: a manifest, the database dump and
    `/data`, without what LEFT_OUT names, without Saved PGNs unless
    `with_pgns`, and without Training data unless `with_training_data`. The database is
    dumped first, so a PGN uploaded meanwhile is at worst a file no row names, and a Chunk
    is at worst bytes no run counts, which a start cuts off. Blocking."""
    manifest = {
        "format": ARCHIVE_FORMAT,
        "plyforge": version("plyforge"),
        "revision": schema_revision(settings.database_url),
        "created_at": now.isoformat(),
        "pgns": with_pgns,
        "training_data": with_training_data,
    }
    left_out = set(LEFT_OUT)
    if not with_pgns:
        left_out.add(PGNS)
    if not with_training_data:
        left_out.add(TRAINING_DATA)
    with tempfile.TemporaryFile() as dump:
        PgTools(settings).dump(dump)
        size = dump.tell()
        dump.seek(0)
        with tarfile.open(fileobj=out, mode="w|") as archive:
            _add(archive, MANIFEST, json.dumps(manifest, indent=2).encode(), now)
            info = tarfile.TarInfo(DUMP)
            info.size, info.mtime = size, int(now.timestamp())
            archive.addfile(info, dump)
            data_dir = settings.data_dir
            if data_dir.is_dir():
                for child in sorted(data_dir.iterdir()):
                    if child.name not in left_out and not child.name.startswith("."):
                        archive.add(child, f"{DATA}/{child.name}", filter=_without_scratch)


def _add(archive: tarfile.TarFile, name: str, content: bytes, now: datetime) -> None:
    info = tarfile.TarInfo(name)
    info.size, info.mtime = len(content), int(now.timestamp())
    archive.addfile(info, BytesIO(content))


def _without_scratch(member: tarfile.TarInfo) -> tarfile.TarInfo | None:
    """Leave out the stores' staging folders and the files in flight in them."""
    if any(part.startswith(".") for part in member.name.split("/")):
        return None
    return member


def restore(settings: Settings, archive_in: IO[bytes], now: datetime) -> None:
    """Replace the instance's database and `/data` with an archive `backup` wrote, then
    migrate it, and mark "PGNs deleted" the tests whose PGNs it doesn't hold, and
    "Training data deleted" the Datagen runs whose Training data it doesn't. Run it with
    the instance stopped. An archive this code can't restore changes nothing; if loading
    its database fails, the one it would replace stays. The dumps taken before migrations
    stay too. Blocking."""
    url = settings.database_url
    data_dir = settings.data_dir
    # After a Postgres upgrade the database has only just been started.
    anyio.run(_wait_for_database, settings)
    staging = data_dir / RESTORING
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        with tempfile.TemporaryFile() as dump:
            _unpack(archive_in, dump, staging, known_revisions(url))
            dump.seek(0)
            _replace_database(settings, dump)
        _replace_data(data_dir, staging / DATA)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    run_migrations(url)
    anyio.run(_record_restore, settings, now)


def _unpack(archive_in: IO[bytes], dump: IO[bytes], staging: Path, known: set[str]) -> None:
    """Check the archive's manifest, copy its database dump to `dump` and unpack its
    `/data` under `staging`."""
    manifest = None
    dumped = False
    try:
        with tarfile.open(fileobj=archive_in, mode="r|") as archive:
            for member in archive:
                if member.name == MANIFEST:
                    manifest = json.load(_member(archive, member))
                    _check_manifest(manifest, known)
                elif manifest is None:
                    raise CannotRestore(f"This is not a Plyforge backup: it has no {MANIFEST}.")
                elif member.name == DUMP:
                    shutil.copyfileobj(_member(archive, member), dump)
                    dumped = True
                elif member.name == DATA or member.name.startswith(f"{DATA}/"):
                    archive.extract(member, staging, filter="data")
                else:
                    raise CannotRestore(f"The backup holds {member.name}, which no backup has.")
    except (tarfile.TarError, json.JSONDecodeError) as error:
        raise CannotRestore(f"The backup can't be read: {error}") from error
    if manifest is None or not dumped:
        raise CannotRestore("The backup is incomplete: it has no database dump.")


def _member(archive: tarfile.TarFile, member: tarfile.TarInfo) -> IO[bytes]:
    file = archive.extractfile(member)
    if file is None:
        raise CannotRestore(f"The backup's {member.name} is not a file.")
    return file


def _check_manifest(manifest: object, known: set[str]) -> None:
    if not isinstance(manifest, dict) or manifest.get("format") != ARCHIVE_FORMAT:
        raise CannotRestore(f"The backup's {MANIFEST} is not one this version can read.")
    revision = manifest.get("revision")
    if revision is not None and revision not in known:
        raise CannotRestore(
            f"The backup is at schema revision {revision}, which {_NEWER} created "
            f"({manifest.get('plyforge')}). Restore it with that version or a later one."
        )


# Where the schema a restore replaces waits until the new one has loaded.
_REPLACED_SCHEMA = "plyforge_replaced"


async def _wait_for_database(settings: Settings) -> None:
    database = Database.connect(settings.database_url)
    try:
        with anyio.fail_after(settings.database_wait_seconds):
            await wait_for_database(database)
    except TimeoutError as error:
        raise CannotRestore(
            f"The database didn't answer within {settings.database_wait_seconds:g} seconds."
        ) from error
    finally:
        await database.dispose()


def _replace_database(settings: Settings, dump: IO[bytes]) -> None:
    """Load the dump in place of the database's schema. The old schema is set aside
    until the dump has loaded, and put back if it fails."""
    engine = create_engine(settings.database_url, poolclass=NullPool)
    try:
        try:
            with engine.begin() as connection:
                connection.execute(text(f"DROP SCHEMA IF EXISTS {_REPLACED_SCHEMA} CASCADE"))
                connection.execute(text(f"ALTER SCHEMA public RENAME TO {_REPLACED_SCHEMA}"))
                connection.execute(text("CREATE SCHEMA public"))
        except DBAPIError as error:
            raise CannotRestore(
                "Could not set the database's schema aside to replace it: the role in the "
                f"database URL must own the public schema. {error.orig}"
            ) from error
        try:
            PgTools(settings).restore(dump)
        except PgToolFailed as error:
            with engine.begin() as connection:
                connection.execute(text("DROP SCHEMA public CASCADE"))
                connection.execute(text(f"ALTER SCHEMA {_REPLACED_SCHEMA} RENAME TO public"))
            raise CannotRestore(f"Loading the backup's database failed. {error}") from error
        with engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {_REPLACED_SCHEMA} CASCADE"))
    finally:
        engine.dispose()


def _replace_data(data_dir: Path, unpacked: Path) -> None:
    """Put the archive's `/data` in place of the instance's. Its Engine mirrors go too:
    they belong to the instance's old Engines."""
    for child in data_dir.iterdir():
        if child.name in {RESTORING, PRE_MIGRATION}:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    if unpacked.is_dir():
        for child in unpacked.iterdir():
            child.replace(data_dir / child.name)


async def _record_restore(settings: Settings, now: datetime) -> None:
    """Note the restore in the restored database, and what files the backup left out."""
    database = Database.connect(settings.database_url)
    try:
        async with database.session() as db:
            await db.execute(update(models.InstanceState).values(restore_id=uuid.uuid4()))
            await db.commit()
            forgotten = await pgns.forget_missing(db, PgnStore(settings.data_dir / PGNS), now)
            store = TrainingDataStore(settings.data_dir / TRAINING_DATA)
            lost = await training_data.forget_missing(db, store, now)
        if forgotten:
            logger.info("Marked %d tests whose PGNs the backup left out", len(forgotten))
        if lost:
            logger.info("Marked %d Datagen runs whose Training data the backup left out", len(lost))
    finally:
        await database.dispose()
