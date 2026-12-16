"""match_configs, match_runs, match_results, match_first_seen: job matching

Revision ID: d2a4c6e8f0b1
Revises: c9f5a7b1e4d3
Create Date: 2026-12-15 12:00:00

Each run scores active jobs against one resume with the scoring config it records
(match_configs). match_first_seen remembers when a job was first matched for a resume, which is
what "new" means. Vectors live outside this database, in data/embeddings.db.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d2a4c6e8f0b1"
down_revision: str | Sequence[str] | None = "c9f5a7b1e4d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "match_configs",
        sa.Column("hash", sa.String(64), primary_key=True),
        sa.Column("body", sa.JSON(), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "match_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "resume_id",
            sa.Integer(),
            sa.ForeignKey("resume_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("match_day", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("stage", sa.String(128), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "config_hash", sa.String(64), sa.ForeignKey("match_configs.hash"), nullable=False
        ),
        sa.Column("embedding_model", sa.String(128), nullable=False),
        sa.Column("resume_schema_version", sa.Integer(), nullable=True),
        sa.Column("resume_extracted_at", sa.DateTime(), nullable=True),
        sa.Column("pid", sa.Integer(), nullable=True),
        sa.Column("active_jobs", sa.Integer(), nullable=True),
        sa.Column("shortlisted", sa.Integer(), nullable=True),
        sa.Column("tier_a", sa.Integer(), nullable=True),
        sa.Column("tier_b", sa.Integer(), nullable=True),
        sa.Column("tier_c", sa.Integer(), nullable=True),
        sa.Column("new_in_run", sa.Integer(), nullable=True),
        sa.Column("new_in_day", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_match_runs_resume_day", "match_runs", ["resume_id", "match_day"])
    op.create_index("ix_match_runs_status", "match_runs", ["status"])
    op.create_table(
        "match_results",
        sa.Column(
            "run_id",
            sa.Integer(),
            sa.ForeignKey("match_runs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id"), primary_key=True),
        sa.Column("tier", sa.String(1), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("title_score", sa.Float(), nullable=False),
        sa.Column("title_overlap", sa.Float(), nullable=False),
        sa.Column("title_emb", sa.Float(), nullable=False),
        sa.Column("matched_resume_title", sa.String(255), nullable=False),
        sa.Column("req_score", sa.Float(), nullable=False),
        sa.Column("req_keyword", sa.Float(), nullable=True),
        sa.Column("req_embedding", sa.Float(), nullable=True),
        sa.Column("skills_matched", sa.JSON(), nullable=False),
        sa.Column("skills_missing", sa.JSON(), nullable=False),
        sa.Column("exp_score", sa.Float(), nullable=False),
        sa.Column("exp_min", sa.Float(), nullable=True),
        sa.Column("exp_max", sa.Float(), nullable=True),
        sa.Column("exp_source", sa.String(16), nullable=False),
        sa.Column("recency_score", sa.Float(), nullable=False),
        sa.Column("age_days", sa.Integer(), nullable=True),
        sa.Column("new_in_run", sa.Boolean(), nullable=False),
        sa.Column("new_in_day", sa.Boolean(), nullable=False),
    )
    op.create_index(
        "ix_match_results_run_tier_score", "match_results", ["run_id", "tier", "score"]
    )
    op.create_table(
        "match_first_seen",
        sa.Column(
            "resume_id",
            sa.Integer(),
            sa.ForeignKey("resume_profiles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id"), primary_key=True),
        sa.Column("first_matched_on", sa.Date(), nullable=False),
        sa.Column("first_matched_at", sa.DateTime(), nullable=False),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("match_runs.id"), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("tier", sa.String(1), nullable=False),
    )
    op.create_index(
        "ix_match_first_seen_resume_day", "match_first_seen", ["resume_id", "first_matched_on"]
    )


def downgrade() -> None:
    op.drop_table("match_first_seen")
    op.drop_table("match_results")
    op.drop_table("match_runs")
    op.drop_table("match_configs")
