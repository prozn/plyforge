"""Batch leases: instance settings, opening seeds and finished pair ranges.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-29 21:56:12.359641
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "instance_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("batch_minutes", sa.Integer(), server_default=sa.text("15"), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_instance_settings_single_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_instance_settings")),
    )
    op.add_column("batches", sa.Column("finished", sa.Text(), server_default="", nullable=False))
    # Earlier reports carried no pair numbers: take a Batch's counted pairs as its first ones.
    op.execute(
        """
        UPDATE batches SET finished = CASE n
            WHEN 0 THEN ''
            WHEN 1 THEN pair_start::text
            ELSE pair_start || '-' || (pair_start + n - 1)
        END
        FROM (SELECT id AS batch_id, (SELECT sum(x) FROM unnest(pentanomial) x) AS n
              FROM batches) counted
        WHERE batches.id = counted.batch_id
        """
    )
    op.add_column(
        "tests",
        sa.Column(
            "opening_seed",
            sa.Integer(),
            server_default=sa.text("floor(random() * 2147483647)::int"),
            nullable=False,
        ),
    )
    op.alter_column("tests", "opening_seed", server_default=None)
    op.drop_column("tests", "next_pair")


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
