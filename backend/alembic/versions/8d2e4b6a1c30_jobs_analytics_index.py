"""covering index for /analytics (active jobs by country, without reading descriptions)

Revision ID: 8d2e4b6a1c30
Revises: 7c1f0e2a9b10
Create Date: 2026-11-28 19:30:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "8d2e4b6a1c30"
down_revision: str | Sequence[str] | None = "7c1f0e2a9b10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLS = [
    "is_active", "country", "posted_date", "company_name", "role_title", "department",
    "experience_min_years", "experience_max_years",
]  # fmt: skip


def upgrade() -> None:
    op.create_index("ix_jobs_analytics", "jobs", COLS)


def downgrade() -> None:
    op.drop_index("ix_jobs_analytics", table_name="jobs")
