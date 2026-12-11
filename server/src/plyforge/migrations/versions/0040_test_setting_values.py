"""Each test's settings as resolved at creation, by path, for its clones to compare with.

Tests created before this revision have the values rebuilt from their columns, as
clones read them until now: only settings their stack resolved, except those every
earlier test had (no Book, no saved PGNs, no adjudication), and an edited priority or
throughput from the test's creation entry in its History, or left out without one.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-11 09:00:00.000000
"""

import json
from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The values as this revision finds them, frozen here: later settings are written at
# creation, so this list never grows.
_ROWS = sa.text(
    """
    SELECT t.id, t.type, t.setting_sources, t.tc, t.pairs, t.elo0, t.elo1, t.elo_model,
        t.alpha, t.beta, t.scale_method, t.syzygy, t.priority, t.throughput, t.book,
        t.save_pgns, t.resign, t.draw, t.base_ref,
        t.dev_profile_name, t.dev_network_sha256, t.dev_threads, t.dev_hash, t.dev_options,
        t.base_profile_name, t.base_network_sha256, t.base_threads, t.base_hash,
        t.base_options,
        s.alpha AS spsa_alpha, s.gamma AS spsa_gamma, s.a_ratio, s.pairs_per_perturbation,
        s.parameters,
        (
            SELECT a.details FROM audit_entries a
            WHERE a.subject_type = 'test' AND a.subject_id = t.id::text
                AND a.action = 'test.created'
            ORDER BY a.id LIMIT 1
        ) AS created
    FROM tests t LEFT JOIN spsa_states s ON s.test_id = t.id
    WHERE t.setting_sources != '{}'::jsonb
    """
)
# Each per-side setting by its name, and the column each side keeps it in after its own.
_SIDE_COLUMNS = (
    ("profile", "profile_name"),
    ("network", "network_sha256"),
    ("threads", "threads"),
    ("hash", "hash"),
    ("options", "options"),
)
_SCHEDULING = ("priority", "throughput")


def _values(row: sa.Row) -> dict[str, object]:
    sources: dict[str, str] = row.setting_sources
    values: dict[str, object] = {
        "tc": row.tc,
        "games": None if row.pairs is None else row.pairs * 2,
        "elo0": row.elo0,
        "elo1": row.elo1,
        "elo_model": row.elo_model,
        "alpha": row.alpha,
        "beta": row.beta,
        "scale_method": row.scale_method,
        "syzygy": row.syzygy,
        "priority": row.priority,
        "throughput": row.throughput,
    }
    if row.type == "spsa" and row.parameters is not None and row.pairs is not None:
        values |= {
            "iterations": row.pairs,
            "spsa_alpha": row.spsa_alpha,
            "spsa_gamma": row.spsa_gamma,
            "a_ratio": row.a_ratio,
            "pairs_per_perturbation": row.pairs_per_perturbation,
            # Each parameter as its author gave it, without the constants derived for it.
            "parameters": [
                {
                    "name": p["name"],
                    "kind": p["kind"],
                    "start": p["start"],
                    "min": p["minimum"],
                    "max": p["maximum"],
                    "c_end": p["c_end"],
                    "r_end": p["r_end"],
                }
                for p in row.parameters
            ],
        }
    settings = {path: value for path, value in values.items() if path in sources}
    # Every test created before these had no Book, saved no PGNs and adjudicated nothing.
    settings["book"] = None if row.book is None else row.book["sha256"]
    settings["save_pgns"] = row.save_pgns
    settings["resign"] = row.resign
    settings["draw"] = row.draw
    created = row.created or {}
    for path in _SCHEDULING:
        if sources.get(path) == "edited":
            if path in created:
                settings[path] = created[path]
            else:
                # An edited live value can't stand in for the one it was created with.
                del settings[path]
    sides = {
        side: {name: getattr(row, f"{side}_{column}") for name, column in _SIDE_COLUMNS}
        for side in ("dev", "base")
    }
    if row.type == "spsa":
        # As a draft of its one configuration gives them.
        settings |= sides["dev"]
    else:
        for side, side_values in sides.items():
            settings |= {f"{side}.{name}": value for name, value in side_values.items()}
        if "base.ref" in sources:
            settings["base.ref"] = row.base_ref
    return settings


def upgrade() -> None:
    op.add_column(
        "tests",
        sa.Column(
            "setting_values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    connection = op.get_bind()
    update = sa.text("UPDATE tests SET setting_values = CAST(:values AS jsonb) WHERE id = :id")
    for row in connection.execute(_ROWS):
        connection.execute(update, {"id": row.id, "values": json.dumps(_values(row))})


def downgrade() -> None:
    # Migrations are forward-only.
    raise NotImplementedError
