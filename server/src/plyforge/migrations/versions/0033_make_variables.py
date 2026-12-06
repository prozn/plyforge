"""Rename a Build profile's make arguments to make variables, in the profiles and in
each test side's Build snapshot.

Revision ID: 0033
Revises: 0032
"""

from typing import TYPE_CHECKING

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("build_profiles", "make_args", new_column_name="make_variables")
    for side in ("dev_build", "base_build"):
        op.execute(
            f"UPDATE tests SET {side} = ({side} - 'make_args') "  # noqa: S608  # side is a fixed column name
            f"|| jsonb_build_object('make_variables', {side} -> 'make_args') "
            f"WHERE {side} ? 'make_args'"
        )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
