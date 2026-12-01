"""company_runs: per-company result of every scrape run (scrape-health analytics)

Revision ID: a4c7d2e91f05
Revises: 8d2e4b6a1c30
Create Date: 2026-11-29 10:10:00

Rows for runs that happened before this table existed are filled by
`uv run python -m jobhunt.run_history` (also run automatically at the end of every scrape).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4c7d2e91f05"
down_revision: str | Sequence[str] | None = "8d2e4b6a1c30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "company_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("scrape_runs.id"), nullable=False),
        sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("company_name", sa.String(255), nullable=False),
        sa.Column("adapter", sa.String(64)),
        sa.Column("platform", sa.String(64)),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("jobs", sa.Integer()),
        sa.Column("jobs_new", sa.Integer()),
        sa.Column("jobs_closed", sa.Integer()),
        sa.Column("duration_s", sa.Float()),
        sa.Column("requests", sa.Integer()),
        sa.Column("error", sa.Text()),
        sa.Column("started_at", sa.DateTime()),
        sa.Column("finished_at", sa.DateTime(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.UniqueConstraint("run_id", "company_id", name="uq_company_runs_run_company"),
    )
    op.create_index("ix_company_runs_run_id", "company_runs", ["run_id"])
    op.create_index("ix_company_runs_finished_at", "company_runs", ["finished_at"])
    op.create_index(
        "ix_company_runs_company_finished", "company_runs", ["company_id", "finished_at"]
    )


def downgrade() -> None:
    op.drop_table("company_runs")
