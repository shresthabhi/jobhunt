"""resume_profiles: extraction runs on request, not on upload

Revision ID: b8e4f6a0d3c2
Revises: a7d3e5f9c2b1
Create Date: 2026-12-13 14:00:00

An uploaded resume now waits with status 'uploaded' until someone asks for extraction, so
`model` and `schema_version` are NULL until then, and `extracted_at` records the last run.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8e4f6a0d3c2"
down_revision: str | Sequence[str] | None = "a7d3e5f9c2b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("resume_profiles") as batch:
        batch.alter_column("model", existing_type=sa.String(128), nullable=True)
        batch.alter_column("schema_version", existing_type=sa.Integer(), nullable=True)
        batch.add_column(sa.Column("extracted_at", sa.DateTime(), nullable=True))
    op.execute("UPDATE resume_profiles SET extracted_at = created_at WHERE status IN ('ok', 'failed')")


def downgrade() -> None:
    op.execute("UPDATE resume_profiles SET model = '' WHERE model IS NULL")
    op.execute("UPDATE resume_profiles SET schema_version = 0 WHERE schema_version IS NULL")
    with op.batch_alter_table("resume_profiles") as batch:
        batch.drop_column("extracted_at")
        batch.alter_column("schema_version", existing_type=sa.Integer(), nullable=False)
        batch.alter_column("model", existing_type=sa.String(128), nullable=False)
