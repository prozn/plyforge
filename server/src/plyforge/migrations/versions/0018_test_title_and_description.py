"""A test's title and description, the author's own words outside the defaults stack.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-03 10:35:17.952929
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tests", sa.Column("title", sa.String(length=120), server_default="", nullable=False)
    )
    op.add_column("tests", sa.Column("description", sa.Text(), server_default="", nullable=False))


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
