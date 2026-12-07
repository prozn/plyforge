"""Public view and search engine indexing, both disabled by default.

Revision ID: 0037
Revises: 0036
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for name in ("public_view", "allow_search_engines"):
        op.add_column(
            "instance_settings",
            sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false()),
        )
