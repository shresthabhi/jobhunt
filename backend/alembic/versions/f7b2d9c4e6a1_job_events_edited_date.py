"""job_events (per-job history) and jobs.edited_date

Revision ID: f7b2d9c4e6a1
Revises: d2a4c6e8f0b1
Create Date: 2026-12-24 12:00:00

Both changes only add: code from before this migration keeps working on the migrated database.
History starts empty. When an older job was first seen is in jobs.first_seen_at.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f7b2d9c4e6a1"
down_revision: str | Sequence[str] | None = "d2a4c6e8f0b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_pk", sa.Integer(), sa.ForeignKey("jobs.id"), nullable=False),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("scrape_runs.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("changes", sa.JSON(), nullable=True),
    )
    op.create_index("ix_job_events_job", "job_events", ["job_pk", "id"])
    op.create_index("ix_job_events_run", "job_events", ["run_id", "kind"])
    op.add_column("jobs", sa.Column("edited_date", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "edited_date")
    op.drop_table("job_events")
