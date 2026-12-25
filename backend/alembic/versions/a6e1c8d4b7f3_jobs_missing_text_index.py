"""indexes for the "open jobs without a description" table on Scrape health

Revision ID: a6e1c8d4b7f3
Revises: f7b2d9c4e6a1
Create Date: 2026-12-25 12:00:00

Only adds indexes: code from before this migration keeps working on the migrated database. Code
that names ix_jobs_missing_text needs it, so migrate before deploying that code.
Each index is committed on its own in SQLite, so both steps can be run again after an interruption.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a6e1c8d4b7f3"
down_revision: str | Sequence[str] | None = "f7b2d9c4e6a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NO_TEXT = sa.text("coalesce(description_text, '') = ''")


def upgrade() -> None:
    op.create_index("ix_jobs_active_company", "jobs", ["is_active", "company_id"],
                    if_not_exists=True)  # fmt: skip
    op.create_index("ix_jobs_missing_text", "jobs", ["is_active", "company_id"],
                    sqlite_where=NO_TEXT, postgresql_where=NO_TEXT, if_not_exists=True)  # fmt: skip


def downgrade() -> None:
    op.drop_index("ix_jobs_missing_text", "jobs", if_exists=True)
    op.drop_index("ix_jobs_active_company", "jobs", if_exists=True)
