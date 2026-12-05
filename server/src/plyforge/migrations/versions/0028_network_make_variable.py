"""Each Build profile's network make variable: the `make` variable a worker sets to the
Network's path, `EVALFILE` unless the profile says otherwise.

Revision ID: 0028
Revises: 0027
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The default fills existing profiles, then goes: null means none, which an insert
    # must be able to store.
    op.add_column(
        "build_profiles",
        sa.Column(
            "network_make_variable",
            sa.String(length=64),
            server_default="EVALFILE",
            nullable=True,
        ),
    )
    op.alter_column("build_profiles", "network_make_variable", server_default=None)


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
