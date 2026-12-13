"""resume_profiles.is_test: mark experimental uploads

Revision ID: a7d3e5f9c2b1
Revises: f1a2b3c4d5e6
Create Date: 2026-12-13 13:00:00

Existing rows were all experiments, so they become test rows.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7d3e5f9c2b1"
down_revision: str | Sequence[str] | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("resume_profiles") as batch:
        batch.add_column(
            sa.Column("is_test", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch.create_index("ix_resume_profiles_is_test", ["is_test"])


def downgrade() -> None:
    with op.batch_alter_table("resume_profiles") as batch:
        batch.drop_index("ix_resume_profiles_is_test")
        batch.drop_column("is_test")
