"""full-text search index over jobs (SQLite FTS5), kept in sync by triggers

Revision ID: 7c1f0e2a9b10
Revises: 593948d62e44
Create Date: 2026-11-27 17:40:00

On non-SQLite databases this migration does nothing; the API then falls back to LIKE search.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "7c1f0e2a9b10"
down_revision: str | Sequence[str] | None = "593948d62e44"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLS = "role_title, company_name, department, location_raw, description_text"


def upgrade() -> None:
    if op.get_bind().dialect.name != "sqlite":
        return
    op.execute(
        f"CREATE VIRTUAL TABLE jobs_fts USING fts5({COLS}, content='jobs', content_rowid='id', "
        "tokenize='porter unicode61 remove_diacritics 2')"
    )
    new = ", ".join(f"new.{c.strip()}" for c in COLS.split(","))
    old = ", ".join(f"old.{c.strip()}" for c in COLS.split(","))
    op.execute(
        f"CREATE TRIGGER jobs_fts_ai AFTER INSERT ON jobs BEGIN "
        f"INSERT INTO jobs_fts(rowid, {COLS}) VALUES (new.id, {new}); END"
    )
    op.execute(
        f"CREATE TRIGGER jobs_fts_ad AFTER DELETE ON jobs BEGIN "
        f"INSERT INTO jobs_fts(jobs_fts, rowid, {COLS}) VALUES ('delete', old.id, {old}); END"
    )
    # only re-index when searchable text changes (not on tracking edits / last_seen updates)
    op.execute(
        f"CREATE TRIGGER jobs_fts_au AFTER UPDATE OF {COLS} ON jobs BEGIN "
        f"INSERT INTO jobs_fts(jobs_fts, rowid, {COLS}) VALUES ('delete', old.id, {old}); "
        f"INSERT INTO jobs_fts(rowid, {COLS}) VALUES (new.id, {new}); END"
    )
    op.execute("INSERT INTO jobs_fts(jobs_fts) VALUES ('rebuild')")


def downgrade() -> None:
    if op.get_bind().dialect.name != "sqlite":
        return
    for t in ("jobs_fts_ai", "jobs_fts_ad", "jobs_fts_au"):
        op.execute(f"DROP TRIGGER IF EXISTS {t}")
    op.execute("DROP TABLE IF EXISTS jobs_fts")
