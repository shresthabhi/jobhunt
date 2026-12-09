"""never-empty sort_date for the Jobs list, and indexes for the "new since" count and facets

sort_date = posted_date, or the day the job was first seen when the source gives no posted
date. It is a VIRTUAL generated column (no stored bytes, no backfill). Its index lets the
default list sort read only the rows of one page instead of sorting every active job.
ix_jobs_facets covers every /jobs/facets column, so the dropdown counts scan a few MB of index
instead of the whole table (descriptions included).

Revision ID: e3a9c4b7d2f1
Revises: c5f1a7d3e2b9
Create Date: 2026-12-08 21:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e3a9c4b7d2f1"
down_revision: str | Sequence[str] | None = "c5f1a7d3e2b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FACET_COLS = [
    "is_active", "country", "city", "workplace_type", "employment_type", "source_platform",
    "company_name",
]  # fmt: skip


def upgrade() -> None:
    # SQLite only (date()); a Postgres port would use CAST(first_seen_at AS date)
    op.execute(
        "ALTER TABLE jobs ADD COLUMN sort_date DATE "
        "GENERATED ALWAYS AS (COALESCE(posted_date, date(first_seen_at))) VIRTUAL"
    )
    op.create_index("ix_jobs_active_sort", "jobs", ["is_active", "sort_date", "id"])
    op.create_index("ix_jobs_active_first_seen", "jobs", ["is_active", "first_seen_at"])
    op.create_index("ix_jobs_facets", "jobs", FACET_COLS)


def downgrade() -> None:
    op.drop_index("ix_jobs_facets", table_name="jobs")
    op.drop_index("ix_jobs_active_first_seen", table_name="jobs")
    op.drop_index("ix_jobs_active_sort", table_name="jobs")
    op.execute("ALTER TABLE jobs DROP COLUMN sort_date")
