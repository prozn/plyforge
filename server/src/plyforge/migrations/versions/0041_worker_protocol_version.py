"""The worker protocol version each worker last spoke, for the Workers table's Needs
upgrade badge.

Every worker known before this revision said hello at protocol version 18, the only
one an instance of that revision accepted.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-13 09:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workers",
        sa.Column("protocol_version", sa.Integer(), nullable=False, server_default="18"),
    )
    op.alter_column("workers", "protocol_version", server_default=None)
