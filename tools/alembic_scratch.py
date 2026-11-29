"""Run an Alembic command against a throwaway, fully migrated Postgres.

    uv run python tools/alembic_scratch.py check
    uv run python tools/alembic_scratch.py revision --autogenerate -m "add engines"

`check` is the `just ci` step that fails when the models and migrations differ.
"""

import os
import sys

from alembic.config import main as alembic_main

from scratch_postgres import migrated_postgres


def main() -> None:
    with migrated_postgres() as url:
        os.environ["DATABASE_URL"] = url
        alembic_main(["-c", "server/alembic.ini", *sys.argv[1:]])


if __name__ == "__main__":
    main()
