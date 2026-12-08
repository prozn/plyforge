"""extra UCI options per side

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-08 17:15:19.144252
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tests", sa.Column("dev_options", sa.String(), server_default="", nullable=False))
    op.add_column(
        "tests", sa.Column("base_options", sa.String(), server_default="", nullable=False)
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
