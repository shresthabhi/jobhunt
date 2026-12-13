"""resume_profiles: reasoning tokens and cost per extraction

Revision ID: c9f5a7b1e4d3
Revises: b8e4f6a0d3c2
Create Date: 2026-12-13 15:00:00

output_tokens already includes the model's hidden thinking; reasoning_tokens says how much of
it was thinking, and cost_usd is pydantic-ai's estimate from public prices.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9f5a7b1e4d3"
down_revision: str | Sequence[str] | None = "b8e4f6a0d3c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("resume_profiles") as batch:
        batch.add_column(sa.Column("reasoning_tokens", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("cost_usd", sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("resume_profiles") as batch:
        batch.drop_column("cost_usd")
        batch.drop_column("reasoning_tokens")
