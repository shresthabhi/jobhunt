"""Scraping-backend-only schema: drop personal tracking, add run checkpoints and a change feed

Revision ID: c5f1a7d3e2b9
Revises: a4c7d2e91f05
Create Date: 2026-12-01 12:00:00

- jobs.track_status / notes / applied_on and the saved_searches table are gone: tracking and
  saved searches belong to the user-facing service, not to the scraper.
- scrape_runs gains planned / options / pid / host / heartbeat_at / resume_count, so a run that
  was stopped or crashed can be resumed with only the companies it had not finished
  (jobhunt/checkpoint.py).
- jobs.updated_at (+ index on updated_at, id) is the cursor for GET /feed/jobs, which downstream
  services (resume matching) use to sync changed jobs incrementally. Existing rows start at
  last_seen_at.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5f1a7d3e2b9"
down_revision: str | Sequence[str] | None = "a4c7d2e91f05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SQLite >= 3.35 drops columns natively (none of these is indexed or used by a trigger)
    for col in ("track_status", "notes", "applied_on"):
        op.drop_column("jobs", col)
    op.drop_table("saved_searches")

    op.add_column("jobs", sa.Column("updated_at", sa.DateTime(), nullable=True))
    op.execute("UPDATE jobs SET updated_at = last_seen_at")
    op.create_index("ix_jobs_updated", "jobs", ["updated_at", "id"])

    op.add_column("scrape_runs", sa.Column("planned", sa.JSON(), nullable=True))
    op.add_column("scrape_runs", sa.Column("options", sa.JSON(), nullable=True))
    op.add_column("scrape_runs", sa.Column("pid", sa.Integer(), nullable=True))
    op.add_column("scrape_runs", sa.Column("host", sa.String(255), nullable=True))
    op.add_column("scrape_runs", sa.Column("heartbeat_at", sa.DateTime(), nullable=True))
    op.add_column(
        "scrape_runs",
        sa.Column("resume_count", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    for col in ("resume_count", "heartbeat_at", "host", "pid", "options", "planned"):
        op.drop_column("scrape_runs", col)
    op.drop_index("ix_jobs_updated", table_name="jobs")
    op.drop_column("jobs", "updated_at")
    op.create_table(
        "saved_searches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False, unique=True),
        sa.Column("filters", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.add_column("jobs", sa.Column("applied_on", sa.Date(), nullable=True))
    op.add_column("jobs", sa.Column("notes", sa.Text(), nullable=True))
    op.add_column(
        "jobs",
        sa.Column("track_status", sa.String(32), nullable=False, server_default="new"),
    )
