"""Add Datagen runs, with their Batches and accepted Chunks, and Engines' datagen settings.

A Datagen run's Batches take their IDs from the same sequence as a Test's, so an ID names
one Batch, whichever kind it is.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-23 14:39:47.777969
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "datagen_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("state", postgresql.ENUM(name="test_state", create_type=False), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("priority", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("throughput", sa.Integer(), server_default=sa.text("100"), nullable=False),
        sa.Column("engine_id", sa.Integer(), nullable=False),
        sa.Column("profile_id", sa.Integer(), nullable=False),
        sa.Column("ref", sa.String(length=255), nullable=False),
        sa.Column("sha", sa.String(length=40), nullable=False),
        sa.Column("profile_name", sa.String(length=64), nullable=False),
        sa.Column("repo_url", sa.String(length=2048), nullable=False),
        sa.Column("build", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("extra_args", sa.Text(), nullable=False),
        sa.Column("bench", sa.Integer(), nullable=True),
        sa.Column("bench_typed", sa.Boolean(), nullable=False),
        sa.Column("network_sha256", sa.String(length=64), nullable=True),
        sa.Column("target_positions", sa.BigInteger(), nullable=False),
        sa.Column("games_per_chunk", sa.Integer(), nullable=False),
        sa.Column("chunks", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("games", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("positions", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("data_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "games_per_chunk > 0", name=op.f("ck_datagen_runs_games_per_chunk_positive")
        ),
        sa.CheckConstraint("throughput > 0", name=op.f("ck_datagen_runs_throughput_positive")),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_datagen_runs_author_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["engine_id", "network_sha256"],
            ["networks.engine_id", "networks.sha256"],
            name="fk_datagen_runs_network_networks",
        ),
        sa.ForeignKeyConstraint(
            ["engine_id"], ["engines.id"], name=op.f("fk_datagen_runs_engine_id_engines")
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["build_profiles.id"],
            name=op.f("fk_datagen_runs_profile_id_build_profiles"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_datagen_runs")),
    )
    op.create_table(
        "datagen_batches",
        sa.Column(
            "id", sa.Integer(), server_default=sa.text("nextval('batches_id_seq')"), nullable=False
        ),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("worker_id", sa.Uuid(), nullable=False),
        sa.Column("chunks", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("chunks_accepted", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("lane_threads", sa.Integer(), nullable=False),
        sa.Column("lane_cpus", postgresql.ARRAY(sa.Integer()), nullable=True),
        sa.Column("superseded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended", postgresql.ENUM(name="batch_end", create_type=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["datagen_runs.id"], name=op.f("fk_datagen_batches_run_id_datagen_runs")
        ),
        sa.ForeignKeyConstraint(
            ["worker_id"], ["workers.id"], name=op.f("fk_datagen_batches_worker_id_workers")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_datagen_batches")),
    )
    op.create_index(op.f("ix_datagen_batches_run_id"), "datagen_batches", ["run_id"], unique=False)
    op.create_index(
        op.f("ix_datagen_batches_worker_id"), "datagen_batches", ["worker_id"], unique=False
    )
    op.create_table(
        "datagen_chunks",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("index", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("positions", sa.Integer(), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["datagen_batches.id"],
            name=op.f("fk_datagen_chunks_batch_id_datagen_batches"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["datagen_runs.id"], name=op.f("fk_datagen_chunks_run_id_datagen_runs")
        ),
        sa.PrimaryKeyConstraint("run_id", "index", name=op.f("pk_datagen_chunks")),
    )
    op.create_index(
        op.f("ix_datagen_chunks_batch_id"), "datagen_chunks", ["batch_id"], unique=False
    )
    op.add_column(
        "build_profiles",
        sa.Column(
            "is_datagen_default", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.create_index(
        "uq_build_profiles_one_datagen_default",
        "build_profiles",
        ["engine_id"],
        unique=True,
        postgresql_where=sa.text("is_datagen_default"),
    )
    op.add_column("engines", sa.Column("datagen_command", sa.Text(), nullable=True))
    op.add_column(
        "engines", sa.Column("datagen_extra_args", sa.Text(), server_default="", nullable=False)
    )


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
