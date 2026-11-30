"""SPRT tests: hypotheses, error rates, an optional maximum, and the verdict with the
totals it froze. History points keep their statistics, worked out when they are added.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30 10:19:17.211904
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from plyforge import stats

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ELO_MODEL = postgresql.ENUM("logistic", "normalized", name="elo_model", create_type=False)
VERDICT = postgresql.ENUM("passed", "failed", name="verdict", create_type=False)

_points = sa.table(
    "results_points",
    sa.column("id", sa.Integer()),
    sa.column("pentanomial", postgresql.ARRAY(sa.Integer())),
    sa.column("elo", sa.Float()),
    sa.column("elo_error", sa.Float()),
)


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

    _add_point_statistics()


def _add_point_statistics() -> None:
    """Give every history point its statistics. Points so far are all Fixed-games ones,
    so they need only the plain Elo. It is worked out with today's `plyforge.stats`,
    which is what the API computed for them on every read until now."""
    for column in ("llr", "sprt_elo", "sprt_elo_low", "sprt_elo_high"):
        op.add_column("results_points", sa.Column(column, sa.Float(), nullable=True))
    op.add_column("results_points", sa.Column("elo", sa.Float(), nullable=True))
    op.add_column("results_points", sa.Column("elo_error", sa.Float(), nullable=True))
    bind = op.get_bind()
    for point_id, pentanomial in bind.execute(sa.select(_points.c.id, _points.c.pentanomial)):
        elo = stats.elo(pentanomial)
        bind.execute(
            _points.update()
            .where(_points.c.id == point_id)
            .values(elo=elo.value, elo_error=elo.error)
        )
    op.alter_column("results_points", "elo", nullable=False)
    op.alter_column("results_points", "elo_error", nullable=False)


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
