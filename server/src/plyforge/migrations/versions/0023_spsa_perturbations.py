"""SPSA tests: their tuning state, the Perturbations issued with their Batches, and
the samples of θ taken as Perturbations are applied.

Revision ID: 0023
Revises: 0022
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE test_type ADD VALUE 'spsa'")
    op.create_table(
        "spsa_states",
        sa.Column("test_id", sa.Integer(), nullable=False),
        sa.Column("parameters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("alpha", sa.Float(), nullable=False),
        sa.Column("gamma", sa.Float(), nullable=False),
        sa.Column("a_offset", sa.Float(), nullable=False),
        sa.Column("pairs_per_perturbation", sa.Integer(), nullable=True),
        sa.Column("theta", postgresql.ARRAY(sa.Float()), nullable=False),
        sa.Column("iterations", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(
            ["test_id"],
            ["tests.id"],
            name=op.f("fk_spsa_states_test_id_tests"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("test_id", name=op.f("pk_spsa_states")),
    )
    op.create_table(
        "perturbations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("k", sa.Integer(), nullable=False),
        sa.Column("signs", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("dev_options", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("base_options", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("pair_start", sa.Integer(), nullable=False),
        sa.Column("pair_count", sa.Integer(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pentanomial", postgresql.ARRAY(sa.Integer()), nullable=True),
        sa.Column("wins", sa.Integer(), nullable=True),
        sa.Column("losses", sa.Integer(), nullable=True),
        sa.Column("draws", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["batches.id"],
            name=op.f("fk_perturbations_batch_id_batches"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_perturbations")),
    )
    op.create_index(op.f("ix_perturbations_batch_id"), "perturbations", ["batch_id"], unique=False)
    op.create_table(
        "spsa_samples",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("test_id", sa.Integer(), nullable=False),
        sa.Column("iteration", sa.Integer(), nullable=False),
        sa.Column("games", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("theta", postgresql.ARRAY(sa.Float()), nullable=False),
        sa.ForeignKeyConstraint(
            ["test_id"],
            ["tests.id"],
            name=op.f("fk_spsa_samples_test_id_tests"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_spsa_samples")),
    )
    op.create_index(op.f("ix_spsa_samples_test_id"), "spsa_samples", ["test_id"], unique=False)


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
