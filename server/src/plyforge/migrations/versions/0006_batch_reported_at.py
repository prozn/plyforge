"""When each Batch was last reported on, for the pace behind a test's ETA (ADR 0004).

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-30 14:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("batches", sa.Column("reported_at", sa.DateTime(timezone=True), nullable=True))
    # Every report set the lease to run out one lease period (5 minutes) later, so a
    # Batch with finished pairs was last reported on one lease period before its lease
    # ends. Without this its pairs would count with no time taken, inflating the pace.
    op.execute(
        "UPDATE batches SET reported_at = lease_expires_at - interval '5 minutes' "
        "WHERE finished <> ''"
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
