"""Toolchain and eligibility: a Build profile's accepted compilers, CPU flags and
operating systems, a test's threads per game and Syzygy requirement, the compilers a
Batch was built with, and workers' operating systems under the protocol's names.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-30 21:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFAULT_COMPILERS_SQL = (
    """'[{"compiler": "gcc", "min_version": null}, {"compiler": "clang", "min_version": null}]'"""
    "::jsonb"
)


def upgrade() -> None:
    op.add_column(
        "build_profiles",
        sa.Column(
            "compilers",
            postgresql.JSONB(),
            server_default=sa.text(DEFAULT_COMPILERS_SQL),
            nullable=False,
        ),
    )
    op.add_column(
        "build_profiles",
        sa.Column(
            "cpu_flags", postgresql.ARRAY(sa.String(32)), server_default="{}", nullable=False
        ),
    )
    op.add_column(
        "build_profiles",
        sa.Column("oses", postgresql.ARRAY(sa.String(16)), server_default="{}", nullable=False),
    )
    op.add_column(
        "tests", sa.Column("dev_threads", sa.Integer(), server_default=sa.text("1"), nullable=False)
    )
    op.add_column(
        "tests",
        sa.Column("base_threads", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("tests", sa.Column("syzygy", sa.Integer(), nullable=True))
    op.add_column("batches", sa.Column("dev_compiler", sa.String(64), nullable=True))
    op.add_column("batches", sa.Column("base_compiler", sa.String(64), nullable=True))
    # CPU flags are now reported per compiler; a worker's next hello reports them again.
    op.execute("UPDATE workers SET capabilities = capabilities - 'cpu_flags'")
    # Workers sent `sys.platform`; the protocol now names operating systems itself.
    op.execute(
        """
        UPDATE workers SET capabilities = jsonb_set(
            capabilities, '{os}',
            to_jsonb(CASE capabilities->>'os'
                WHEN 'darwin' THEN 'macos'
                WHEN 'win32' THEN 'windows'
                ELSE 'linux' END)
        )
        """
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
