"""Resignation and evaluation-based draw adjudication settings on tests and instance defaults.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-10 09:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tests", sa.Column("resign", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column(
        "tests", sa.Column("draw", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    # Both rules are off by default until an admin enables them.
    op.execute(
        "UPDATE instance_defaults "
        """SET settings = settings || '{"resign": null, "draw": null}'::jsonb"""
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
