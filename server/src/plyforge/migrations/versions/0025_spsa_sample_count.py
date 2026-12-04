"""Each SPSA test counts its samples of θ, so a page can tell its copy has a gap.

Revision ID: 0025
Revises: 0024
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "spsa_states",
        sa.Column("samples", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.execute(
        "UPDATE spsa_states SET samples = counted.samples FROM ("
        "SELECT test_id, count(*) AS samples FROM spsa_samples GROUP BY test_id"
        ") AS counted WHERE counted.test_id = spsa_states.test_id"
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
