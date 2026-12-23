"""The Lane each Batch is leased to, and whether a newer lease superseded it.

Batches so far took every CPU thread their worker had, and only a worker's newest one
counted.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-22 12:00:00.000000
"""

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("batches", sa.Column("lane_threads", sa.Integer()))
    op.add_column("batches", sa.Column("lane_cpus", sa.ARRAY(sa.Integer())))
    op.add_column(
        "batches",
        sa.Column("superseded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.execute(
        """
        UPDATE batches SET
            lane_threads = (workers.capabilities ->> 'threads')::integer,
            superseded = batches.id < newest.id
        FROM workers
        JOIN (SELECT worker_id, max(id) AS id FROM batches GROUP BY worker_id) AS newest
            ON newest.worker_id = workers.id
        WHERE workers.id = batches.worker_id
        """
    )
    op.alter_column("batches", "lane_threads", nullable=False)
