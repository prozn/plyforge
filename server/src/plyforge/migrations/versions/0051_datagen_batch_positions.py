"""Count positions per datagen Batch

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-24 19:29:43.803358
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "datagen_batches",
        sa.Column("positions", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.execute(
        """
        UPDATE datagen_batches SET positions = accepted.positions
        FROM (
            SELECT batch_id, sum(positions) AS positions FROM datagen_chunks GROUP BY batch_id
        ) AS accepted
        WHERE accepted.batch_id = datagen_batches.id
        """
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
