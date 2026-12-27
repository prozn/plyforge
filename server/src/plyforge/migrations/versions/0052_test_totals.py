"""Keep each test's totals on its row, rather than add up its Batches on every read

`pairs_settled` starts at 0, which is always right: a test's next offer moves it up.

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-27 12:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tests",
        sa.Column(
            "reported_pentanomial",
            sa.ARRAY(sa.Integer()),
            server_default="{0,0,0,0,0}",
            nullable=False,
        ),
    )
    # Games may outnumber a 32-bit integer, where pairs can't.
    for name in ("reported_wins", "reported_losses", "reported_draws"):
        op.add_column(
            "tests", sa.Column(name, sa.BigInteger(), server_default=sa.text("0"), nullable=False)
        )
    for name in ("verdict_wins", "verdict_losses", "verdict_draws"):
        op.alter_column("tests", name, type_=sa.BigInteger())
    op.add_column(
        "tests",
        sa.Column("pairs_settled", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "tests",
        sa.Column("reported_endings", postgresql.JSONB(), server_default="{}", nullable=False),
    )
    op.add_column(
        "tests", sa.Column("built", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.execute(
        """
        WITH totals AS (
            SELECT
                test_id,
                ARRAY[
                    sum(pentanomial[1]), sum(pentanomial[2]), sum(pentanomial[3]),
                    sum(pentanomial[4]), sum(pentanomial[5])
                ]::integer[] AS pentanomial,
                sum(wins) AS wins,
                sum(losses) AS losses,
                sum(draws) AS draws,
                bool_or(built) AS built
            FROM batches GROUP BY test_id
        ),
        counted AS (
            SELECT batches.test_id, ending.key AS ending, sum(ending.value::integer) AS games
            FROM batches, jsonb_each_text(batches.endings) AS ending
            GROUP BY batches.test_id, ending.key
        ),
        endings AS (
            SELECT test_id, jsonb_object_agg(ending, games) AS endings
            FROM counted GROUP BY test_id
        )
        UPDATE tests SET
            reported_pentanomial = totals.pentanomial,
            reported_wins = totals.wins,
            reported_losses = totals.losses,
            reported_draws = totals.draws,
            reported_endings = coalesce(endings.endings, '{}'),
            built = totals.built
        FROM totals LEFT JOIN endings USING (test_id)
        WHERE totals.test_id = tests.id
        """
    )
    op.create_index(
        "ix_batches_test_id_pair_stop",
        "batches",
        ["test_id", sa.literal_column("(pair_start + pair_count)")],
    )
    op.create_index("ix_spsa_samples_test_id_at", "spsa_samples", ["test_id", "at"])
    op.drop_index("ix_spsa_samples_test_id", "spsa_samples")


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
