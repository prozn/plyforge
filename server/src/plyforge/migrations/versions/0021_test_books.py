"""Snapshot each test's Book, give the instance's defaults no Book, and record who
deleted a Book and when.

Revision ID: 0021
Revises: 0020
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("tests", sa.Column("book", postgresql.JSONB(), nullable=True))
    op.add_column("books", sa.Column("deleted_by_id", sa.Integer(), nullable=True))
    op.add_column("books", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        op.f("fk_books_deleted_by_id_users"), "books", "users", ["deleted_by_id"], ["id"]
    )
    # Tests went on playing from the start position until an admin picks a Book.
    op.execute("""UPDATE instance_defaults SET settings = settings || '{"book": null}'::jsonb""")


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
