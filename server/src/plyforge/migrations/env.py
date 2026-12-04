"""Alembic environment. Migrations run with the synchronous psycopg driver."""

import os

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from plyforge.models import Base
from plyforge.settings import Settings

config = context.config


def _url() -> str:
    url = config.get_main_option("sqlalchemy.url") or os.environ.get("DATABASE_URL", "")
    return Settings.model_validate({"url": "http://localhost", "database_url": url}).database_url


def run() -> None:
    engine = create_engine(_url(), poolclass=NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            compare_type=True,
            # Commit after each revision: Postgres refuses to use an enum value added by
            # `ALTER TYPE ... ADD VALUE` until that transaction commits, so a later
            # revision that uses the value must not share its transaction.
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()


run()
