"""The test defaults stack: instance and Engine defaults per test type, Presets, and
the sources, Overrides and Bench provenance each test snapshots.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-03 09:18:09.323793
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TEST_TYPE = postgresql.ENUM(name="test_type", create_type=False)

# The instance defaults an instance starts with: what the test form defaulted to before.
COMMON = {"tc": "10+0.1", "scale_method": "base", "syzygy": None, "priority": 0}
SHIPPED = {
    "fixed_games": {**COMMON, "games": 1000, "throughput": 100, "threads": 1},
    "sprt": {
        **COMMON,
        "games": None,
        "elo0": 0,
        "elo1": 2,
        "elo_model": "normalized",
        "alpha": 0.05,
        "beta": 0.05,
        "throughput": 100,
        "threads": 1,
    },
}


def upgrade() -> None:
    instance_defaults = op.create_table(
        "instance_defaults",
        sa.Column("type", TEST_TYPE, nullable=False),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("type", name=op.f("pk_instance_defaults")),
    )
    op.bulk_insert(
        instance_defaults,
        [{"type": test_type, "settings": settings} for test_type, settings in SHIPPED.items()],
    )
    op.create_table(
        "engine_defaults",
        sa.Column("engine_id", sa.Integer(), nullable=False),
        sa.Column("type", TEST_TYPE, nullable=False),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["engine_id"],
            ["engines.id"],
            name=op.f("fk_engine_defaults_engine_id_engines"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("engine_id", "type", name=op.f("pk_engine_defaults")),
    )
    op.create_table(
        "presets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("engine_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["engine_id"],
            ["engines.id"],
            name=op.f("fk_presets_engine_id_engines"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_presets")),
        sa.UniqueConstraint("engine_id", "name", name=op.f("uq_presets_engine_id")),
    )
    op.add_column(
        "tests",
        sa.Column("dev_bench_typed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "tests",
        sa.Column(
            "base_bench_typed", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "tests",
        sa.Column(
            "setting_sources",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column(
        "tests",
        sa.Column(
            "overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column("tests", sa.Column("preset", sa.String(length=64), nullable=True))
    # Each side's Build profile name as it is now, for the tests created before.
    for side in ("dev", "base"):
        column = f"{side}_profile_name"
        op.add_column("tests", sa.Column(column, sa.String(length=64), nullable=True))
        op.execute(
            f"UPDATE tests SET {column} = build_profiles.name FROM build_profiles "  # noqa: S608  # the column name is one of two literals
            f"WHERE build_profiles.id = tests.{side}_profile_id"
        )
        op.alter_column("tests", column, nullable=False)


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
