"""Snapshot each side's Network of a test, by hash, as one of its own Engine's.

Revision ID: 0031
Revises: 0030
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for side in ("dev", "base"):
        op.add_column("tests", sa.Column(f"{side}_network_sha256", sa.String(64), nullable=True))
        op.create_foreign_key(
            f"fk_tests_{side}_network_networks",
            "tests",
            "networks",
            [f"{side}_engine_id", f"{side}_network_sha256"],
            ["engine_id", "sha256"],
        )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
