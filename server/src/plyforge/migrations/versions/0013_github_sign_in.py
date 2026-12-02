"""GitHub sign-in: the instance's OAuth app and each account's linked GitHub identity.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-02 15:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "instance_settings",
        sa.Column("github_sign_in", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "instance_settings", sa.Column("github_client_id", sa.String(length=255), nullable=True)
    )
    op.add_column(
        "instance_settings",
        sa.Column("github_client_secret", sa.String(length=255), nullable=True),
    )
    op.add_column("users", sa.Column("github_id", sa.BigInteger(), nullable=True))
    op.add_column("users", sa.Column("github_login", sa.String(length=39), nullable=True))
    op.create_unique_constraint(op.f("uq_users_github_id"), "users", ["github_id"])
    op.create_check_constraint(
        "sign_in_method", "users", "password_hash IS NOT NULL OR github_id IS NOT NULL"
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
