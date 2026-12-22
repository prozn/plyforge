"""Perturbations stored before they are drawn: no k, signs or option values until then.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-22 09:00:00.000000
"""

from typing import TYPE_CHECKING

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column in ("k", "signs", "dev_options", "base_options"):
        op.alter_column("perturbations", column, nullable=True)
