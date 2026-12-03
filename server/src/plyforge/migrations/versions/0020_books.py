"""Add Books and the instance's cap on their size.

Revision ID: 0020
Revises: 0019
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "books",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("variant", sa.Enum("standard", "frc", name="book_variant"), nullable=False),
        sa.Column("format", sa.Enum("epd", "pgn", name="book_format"), nullable=False),
        sa.Column("positions", sa.Integer(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("plies", sa.Integer(), nullable=True),
        sa.Column("source_url", sa.String(length=2048), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=True),
        sa.Column("added_by_id", sa.Integer(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "plies IS NULL OR (format = 'pgn' AND plies > 0)", name=op.f("ck_books_plies")
        ),
        sa.ForeignKeyConstraint(
            ["added_by_id"], ["users.id"], name=op.f("fk_books_added_by_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_books")),
        sa.UniqueConstraint("sha256", name=op.f("uq_books_sha256")),
    )
    op.create_index("uq_books_name_lower", "books", [sa.literal_column("lower(name)")], unique=True)
    op.add_column(
        "instance_settings",
        sa.Column("max_book_mb", sa.Integer(), server_default=sa.text("512"), nullable=False),
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
