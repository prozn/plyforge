"""Disabled workers: who disabled a worker, when, why and at which level.

Revision ID: 0035
Revises: 0034
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    disable_level = sa.Enum("owner", "approver", name="disable_level")
    disable_level.create(op.get_bind())
    op.add_column("workers", sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("workers", sa.Column("disabled_reason", sa.String(500), nullable=True))
    op.add_column(
        "workers",
        sa.Column("disabled_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.add_column("workers", sa.Column("disabled_level", disable_level, nullable=True))


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
