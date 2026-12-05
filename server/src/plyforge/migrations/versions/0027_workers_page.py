"""The Workers page: each worker's bench speed per slot, the inactive threshold, and
why the instance ended a Batch early.

Revision ID: 0027
Revises: 0026
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    batch_end = sa.Enum("blocked", "stopped", name="batch_end")
    batch_end.create(op.get_bind())
    op.add_column("batches", sa.Column("ended", batch_end, nullable=True))
    op.add_column("workers", sa.Column("slot_nps", postgresql.ARRAY(sa.Float()), nullable=True))
    op.add_column(
        "instance_settings",
        sa.Column("inactive_minutes", sa.Integer(), server_default=sa.text("5"), nullable=False),
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
