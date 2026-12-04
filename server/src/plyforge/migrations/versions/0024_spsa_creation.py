"""SPSA tests members create: the instance's SPSA defaults, and each test's A-ratio.

Revision ID: 0024
Revises: 0023
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TEST_TYPE = postgresql.ENUM(name="test_type", create_type=False)

# The SPSA defaults an instance starts with. The schedule's are `spsa.Settings`' own,
# as Fishtest and OpenBench use; `test_spsa_creation.py` checks they still agree. A
# Perturbation covers twice its Batch's concurrency unless a layer says otherwise.
SPSA_DEFAULTS = {
    "tc": "10+0.1",
    "scale_method": "base",
    "syzygy": None,
    "book": None,
    "priority": 0,
    "throughput": 100,
    "threads": 1,
    "hash": 16,
    "iterations": 10_000,
    "spsa_alpha": 0.602,
    "spsa_gamma": 0.101,
    "a_ratio": 0.1,
    "pairs_per_perturbation": None,
}


def upgrade() -> None:
    instance_defaults = sa.table(
        "instance_defaults",
        sa.column("type", TEST_TYPE),
        sa.column("settings", postgresql.JSONB()),
    )
    op.bulk_insert(instance_defaults, [{"type": "spsa", "settings": SPSA_DEFAULTS}])
    op.add_column("spsa_states", sa.Column("a_ratio", sa.Float(), nullable=True))
    op.execute(
        "UPDATE spsa_states SET a_ratio = spsa_states.a_offset / tests.pairs "
        "FROM tests WHERE tests.id = spsa_states.test_id"
    )
    op.alter_column("spsa_states", "a_ratio", nullable=False)


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
