"""Add per-side Hash snapshots and default new tests to 16 MB per side.

Revision ID: 0019
Revises: 0018
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tests", sa.Column("dev_hash", sa.Integer(), nullable=True))
    op.add_column("tests", sa.Column("base_hash", sa.Integer(), nullable=True))
    op.execute("""UPDATE instance_defaults SET settings = settings || '{"hash": 16}'::jsonb""")


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
