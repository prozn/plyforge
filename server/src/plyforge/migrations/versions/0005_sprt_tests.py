"""SPRT tests: hypotheses, error rates, an optional maximum, and the verdict with the
totals it froze.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30 10:19:17.211904
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ELO_MODEL = postgresql.ENUM("logistic", "normalized", name="elo_model", create_type=False)
VERDICT = postgresql.ENUM("passed", "failed", name="verdict", create_type=False)


def upgrade() -> None:
    op.execute("ALTER TYPE test_type ADD VALUE 'sprt'")
    bind = op.get_bind()
    ELO_MODEL.create(bind)
    VERDICT.create(bind)
    op.alter_column("tests", "pairs", existing_type=sa.Integer(), nullable=True)
    op.add_column("tests", sa.Column("elo0", sa.Float(), nullable=True))
    op.add_column("tests", sa.Column("elo1", sa.Float(), nullable=True))
    op.add_column("tests", sa.Column("elo_model", ELO_MODEL, nullable=True))
    op.add_column("tests", sa.Column("alpha", sa.Float(), nullable=True))
    op.add_column("tests", sa.Column("beta", sa.Float(), nullable=True))
    op.add_column("tests", sa.Column("verdict", VERDICT, nullable=True))
    op.add_column(
        "tests", sa.Column("verdict_pentanomial", postgresql.ARRAY(sa.Integer()), nullable=True)
    )
    op.add_column("tests", sa.Column("verdict_wins", sa.Integer(), nullable=True))
    op.add_column("tests", sa.Column("verdict_losses", sa.Integer(), nullable=True))
    op.add_column("tests", sa.Column("verdict_draws", sa.Integer(), nullable=True))


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
