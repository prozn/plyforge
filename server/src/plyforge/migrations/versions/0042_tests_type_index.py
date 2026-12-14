"""An index for the test list's type filter.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-14 09:00:00.000000
"""

from typing import TYPE_CHECKING

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_tests_type_id", "tests", ["type", "id"])
