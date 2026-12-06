"""Clear the Network of each test side whose Build profile sets no network make
variable: that side builds without one, so the test no longer shows one.

Revision ID: 0032
Revises: 0031
"""

from typing import TYPE_CHECKING

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A snapshot without the key predates network make variables and reads as EVALFILE;
    # only an explicit null means none.
    op.execute(
        "UPDATE tests SET dev_network_sha256 = NULL "
        "WHERE dev_build -> 'network_make_variable' = 'null'::jsonb"
    )
    op.execute(
        "UPDATE tests SET base_network_sha256 = NULL "
        "WHERE base_build -> 'network_make_variable' = 'null'::jsonb"
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
