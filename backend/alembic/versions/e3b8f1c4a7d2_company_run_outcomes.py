"""company_runs: per-company outcome detail (complete, continuing, reactivated, ...)

Revision ID: e3b8f1c4a7d2
Revises: e3a9c4b7d2f1
Create Date: 2026-12-10 12:00:00

Each company's row in a scrape run now records whether the fetch was complete (full board) or
partial, how many jobs were new / continuing / reactivated / updated / closed, how many were
stored from the listing only (no detail request), and why closing was skipped if it was.
Existing rows keep NULL in the new columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3b8f1c4a7d2"
down_revision: str | Sequence[str] | None = "e3a9c4b7d2f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INT_COLUMNS = ("jobs_continuing", "jobs_reactivated", "jobs_updated", "jobs_listing_only")


def upgrade() -> None:
    op.add_column("company_runs", sa.Column("complete", sa.Boolean(), nullable=True))
    for col in _INT_COLUMNS:
        op.add_column("company_runs", sa.Column(col, sa.Integer(), nullable=True))
    op.add_column("company_runs", sa.Column("closing_skipped", sa.Text(), nullable=True))


def downgrade() -> None:
    for col in ("closing_skipped", *reversed(_INT_COLUMNS), "complete"):
        op.drop_column("company_runs", col)
