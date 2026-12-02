"""The audit log: who changed what across the instance, and each test's History.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-02 17:44:20.077459
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audit_entries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("actor_name", sa.String(length=39), nullable=True),
        sa.Column("token_label", sa.String(length=100), nullable=True),
        # Text, not Postgres enums, so later actions need no migration.
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("subject_type", sa.String(length=64), nullable=False),
        sa.Column("subject_id", sa.String(length=64), nullable=True),
        sa.Column("subject_label", sa.String(length=255), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("in_log", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_audit_entries_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_entries")),
    )
    op.create_index(op.f("ix_audit_entries_action"), "audit_entries", ["action"])
    op.create_index(op.f("ix_audit_entries_actor_id"), "audit_entries", ["actor_id"])
    op.create_index(
        "ix_audit_entries_in_log",
        "audit_entries",
        ["at", "id"],
        postgresql_where=sa.text("in_log"),
    )
    op.create_index(
        "ix_audit_entries_subject", "audit_entries", ["subject_type", "subject_id", "at", "id"]
    )
    # Tests made before the audit log existed get the creation entry their History starts
    # with, from their author and creation time. As at creation, the instance-wide log
    # shows it only for a priority other than the default.
    op.execute(
        """
        INSERT INTO audit_entries (
            at, actor_id, actor_name, action, subject_type, subject_id, subject_label,
            details, in_log
        )
        SELECT
            t.created_at, t.author_id, u.username, 'test.created', 'test', t.id::text,
            left(e.slug || ' ' || t.dev_ref || ' vs ' || t.base_ref, 255),
            jsonb_build_object('priority', t.priority, 'throughput', t.throughput),
            t.priority <> 0
        FROM tests t
        JOIN users u ON u.id = t.author_id
        JOIN engines e ON e.id = t.dev_engine_id
        ORDER BY t.id
        """
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
