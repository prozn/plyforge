"""File failures: a Block for a worker that couldn't fetch or verify a file a test plays
with, recording the file's SHA-256.

Revision ID: 0022
Revises: 0021
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE block_reason ADD VALUE 'file_failed'")
    op.add_column("test_blocks", sa.Column("file", sa.String(length=64), nullable=True))


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
