"""Engines, Build profiles, Fixed-games tests, workers, worker tokens and Batches.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29 16:01:33.397206
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "engines",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("repo_url", sa.String(length=2048), nullable=False),
        sa.Column("default_base_ref", sa.String(length=255), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name=op.f("fk_engines_created_by_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_engines")),
        sa.UniqueConstraint("slug", name=op.f("uq_engines_slug")),
    )
    op.create_table(
        "worker_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_worker_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_worker_tokens_token_hash")),
    )
    op.create_index(op.f("ix_worker_tokens_user_id"), "worker_tokens", ["user_id"], unique=False)
    op.create_table(
        "build_profiles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("engine_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("build_dir", sa.String(length=255), nullable=False),
        sa.ForeignKeyConstraint(
            ["engine_id"],
            ["engines.id"],
            name=op.f("fk_build_profiles_engine_id_engines"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_build_profiles")),
        sa.UniqueConstraint("engine_id", "name", name=op.f("uq_build_profiles_engine_id")),
    )
    op.create_index(
        "uq_build_profiles_one_default",
        "build_profiles",
        ["engine_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.create_table(
        "workers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("token_id", sa.Integer(), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("capabilities", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["token_id"], ["worker_tokens.id"], name=op.f("fk_workers_token_id_worker_tokens")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workers")),
    )
    op.create_table(
        "tests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("type", sa.Enum("fixed_games", name="test_type"), nullable=False),
        sa.Column(
            "state", sa.Enum("pending", "running", "finished", name="test_state"), nullable=False
        ),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dev_engine_id", sa.Integer(), nullable=False),
        sa.Column("dev_profile_id", sa.Integer(), nullable=False),
        sa.Column("dev_ref", sa.String(length=255), nullable=False),
        sa.Column("dev_sha", sa.String(length=40), nullable=False),
        sa.Column("base_engine_id", sa.Integer(), nullable=False),
        sa.Column("base_profile_id", sa.Integer(), nullable=False),
        sa.Column("base_ref", sa.String(length=255), nullable=False),
        sa.Column("base_sha", sa.String(length=40), nullable=False),
        sa.Column("tc", sa.String(length=64), nullable=False),
        sa.Column("pairs", sa.Integer(), nullable=False),
        sa.Column("next_pair", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], name=op.f("fk_tests_author_id_users")),
        sa.ForeignKeyConstraint(
            ["base_engine_id"], ["engines.id"], name=op.f("fk_tests_base_engine_id_engines")
        ),
        sa.ForeignKeyConstraint(
            ["base_profile_id"],
            ["build_profiles.id"],
            name=op.f("fk_tests_base_profile_id_build_profiles"),
        ),
        sa.ForeignKeyConstraint(
            ["dev_engine_id"], ["engines.id"], name=op.f("fk_tests_dev_engine_id_engines")
        ),
        sa.ForeignKeyConstraint(
            ["dev_profile_id"],
            ["build_profiles.id"],
            name=op.f("fk_tests_dev_profile_id_build_profiles"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tests")),
    )
    op.create_table(
        "batches",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("test_id", sa.Integer(), nullable=False),
        sa.Column("worker_id", sa.Uuid(), nullable=False),
        sa.Column("pair_start", sa.Integer(), nullable=False),
        sa.Column("pair_count", sa.Integer(), nullable=False),
        sa.Column("concurrency", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pentanomial", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("wins", sa.Integer(), nullable=False),
        sa.Column("losses", sa.Integer(), nullable=False),
        sa.Column("draws", sa.Integer(), nullable=False),
        sa.Column("endings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["test_id"], ["tests.id"], name=op.f("fk_batches_test_id_tests"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"], ["workers.id"], name=op.f("fk_batches_worker_id_workers")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_batches")),
    )
    op.create_index(op.f("ix_batches_test_id"), "batches", ["test_id"], unique=False)
    op.create_index(op.f("ix_batches_worker_id"), "batches", ["worker_id"], unique=False)


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
