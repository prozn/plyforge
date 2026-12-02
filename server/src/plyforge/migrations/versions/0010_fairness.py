"""Fairness across tests: a test's priority and throughput, and the Engines an admin
pins a worker to.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-01 12:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tests", sa.Column("priority", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )
    op.add_column(
        "tests",
        sa.Column("throughput", sa.Integer(), server_default=sa.text("100"), nullable=False),
    )
    op.create_check_constraint("throughput_positive", "tests", "throughput > 0")
    op.create_table(
        "worker_engine_pins",
        sa.Column("worker_id", sa.Uuid(), nullable=False),
        sa.Column("engine_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["worker_id"],
            ["workers.id"],
            name=op.f("fk_worker_engine_pins_worker_id_workers"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["engine_id"],
            ["engines.id"],
            name=op.f("fk_worker_engine_pins_engine_id_engines"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("worker_id", "engine_id", name=op.f("pk_worker_engine_pins")),
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
