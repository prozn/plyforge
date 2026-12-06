"""Let a Build profile name the make targets it builds; none builds make's default.

Revision ID: 0034
Revises: 0033
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Test snapshots without the key read as no targets, so they need no change.
    op.add_column(
        "build_profiles",
        sa.Column("make_targets", ARRAY(sa.String(64)), server_default="{}", nullable=False),
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
