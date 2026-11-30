"""NPS scaling, the bench check and Blocks: Reference NPS on Engines, Build profiles and
tests, each test's expected benches, each Batch's NPS factor, and the workers Blocked
from a test.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30 16:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCALE_METHOD = postgresql.ENUM("base", "dev", "mean", name="scale_method", create_type=False)
BLOCK_REASON = postgresql.ENUM(
    "bench_mismatch", "bench_failed", "too_slow", name="block_reason", create_type=False
)
SIDE = postgresql.ENUM("dev", "base", name="side", create_type=False)


def upgrade() -> None:
    bind = op.get_bind()
    for enum in (SCALE_METHOD, BLOCK_REASON, SIDE):
        enum.create(bind)
    op.add_column(
        "instance_settings",
        sa.Column("max_nps_factor", sa.Float(), server_default=sa.text("3.0"), nullable=False),
    )
    op.add_column(
        "engines",
        sa.Column("reference_nps", sa.Integer(), server_default=sa.text("1000000"), nullable=False),
    )
    op.add_column("build_profiles", sa.Column("reference_nps", sa.Integer(), nullable=True))
    op.add_column(
        "build_profiles",
        sa.Column("check_bench", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    # Tests so far were created with no bench check: the first bench reported for each
    # side becomes the expected one.
    op.add_column("tests", sa.Column("dev_bench", sa.Integer(), nullable=True))
    op.add_column("tests", sa.Column("base_bench", sa.Integer(), nullable=True))
    op.add_column(
        "tests",
        sa.Column("reference_nps", sa.Integer(), server_default=sa.text("1000000"), nullable=False),
    )
    op.add_column(
        "tests",
        sa.Column("scale_method", SCALE_METHOD, server_default="base", nullable=False),
    )
    op.add_column("batches", sa.Column("nps_factor", sa.Float(), nullable=True))
    op.create_table(
        "test_blocks",
        sa.Column("test_id", sa.Integer(), nullable=False),
        sa.Column("worker_id", sa.Uuid(), nullable=False),
        sa.Column("reason", BLOCK_REASON, nullable=False),
        sa.Column("side", SIDE, nullable=True),
        sa.Column("expected", sa.Integer(), nullable=True),
        sa.Column("reported", postgresql.ARRAY(sa.Integer()), nullable=True),
        sa.Column("nps_factor", sa.Float(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["test_id"], ["tests.id"], name=op.f("fk_test_blocks_test_id_tests"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["workers.id"],
            name=op.f("fk_test_blocks_worker_id_workers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("test_id", "worker_id", name=op.f("pk_test_blocks")),
    )
    op.create_index(op.f("ix_test_blocks_worker_id"), "test_blocks", ["worker_id"], unique=False)


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
