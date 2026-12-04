"""Tests may save PGNs: a row per Batch's uploaded file, two retention settings, and
"Save PGNs" off in the instance's defaults.

Revision ID: 0026
Revises: 0025
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pgn_files",
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("test_id", sa.Integer(), nullable=False),
        sa.Column("games", sa.Integer(), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["batches.id"],
            name=op.f("fk_pgn_files_batch_id_batches"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["test_id"], ["tests.id"], name=op.f("fk_pgn_files_test_id_tests"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("batch_id", name=op.f("pk_pgn_files")),
    )
    op.create_index(op.f("ix_pgn_files_test_id"), "pgn_files", ["test_id"], unique=False)
    op.add_column("instance_settings", sa.Column("pgn_retention_days", sa.Integer(), nullable=True))
    op.add_column("instance_settings", sa.Column("pgn_max_mb", sa.Integer(), nullable=True))
    op.add_column(
        "tests",
        sa.Column("save_pgns", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("tests", sa.Column("pgns_deleted_at", sa.DateTime(timezone=True), nullable=True))
    # Tests went on saving no PGNs until an admin switches it on.
    op.execute(
        """UPDATE instance_defaults SET settings = settings || '{"save_pgns": false}'::jsonb"""
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
