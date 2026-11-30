"""Build failures and time losses: two more Block reasons, a failed build's log tail,
a time-loss Block's counts, which Batches' workers built the engines, which Batches
no longer count toward a time-loss Block, and the game endings an SPRT's verdict froze.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-30 18:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE block_reason ADD VALUE 'build_failed'")
    op.execute("ALTER TYPE block_reason ADD VALUE 'time_losses'")
    op.add_column("test_blocks", sa.Column("log", sa.Text(), nullable=True))
    op.add_column("test_blocks", sa.Column("time_forfeits", sa.Integer(), nullable=True))
    op.add_column("test_blocks", sa.Column("games", sa.Integer(), nullable=True))
    op.add_column("tests", sa.Column("verdict_endings", postgresql.JSONB(), nullable=True))
    op.add_column(
        "batches",
        sa.Column("built", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "batches",
        sa.Column(
            "time_loss_count_reset", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
