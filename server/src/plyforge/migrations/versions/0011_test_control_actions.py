"""Test control actions: a test may be paused, and cancelled.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-02 12:00:00.000000
"""

from typing import TYPE_CHECKING

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE test_state ADD VALUE 'paused' AFTER 'running'")
    op.execute("ALTER TYPE test_state ADD VALUE 'cancelled' AFTER 'finished'")


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
