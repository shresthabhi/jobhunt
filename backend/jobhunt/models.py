"""ORM models. Every scraped field is nullable: unknown data is stored as NULL, never guessed."""

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from jobhunt.db import Base


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    slug: Mapped[str] = mapped_column(String(255), unique=True)
    sector: Mapped[str | None] = mapped_column(String(255))
    technology_focus: Mapped[str | None] = mapped_column(String(255))
    website: Mapped[str | None] = mapped_column(String(1024))
    careers_url: Mapped[str | None] = mapped_column(String(1024))

    # What the input CSV claimed (kept so corrections are auditable)
    csv_platform: Mapped[str | None] = mapped_column(String(255))
    csv_board_token: Mapped[str | None] = mapped_column(String(255))
    csv_api_endpoint: Mapped[str | None] = mapped_column(Text)
    csv_verification_status: Mapped[str | None] = mapped_column(Text)
    csv_confidence: Mapped[str | None] = mapped_column(String(32))
    csv_notes: Mapped[str | None] = mapped_column(Text)

    # What discovery / adapters observed live
    detected_platform: Mapped[str | None] = mapped_column(String(64))
    board_token: Mapped[str | None] = mapped_column(String(255))
    api_endpoint: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[str | None] = mapped_column(Text)
    adapter_tag: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str | None] = mapped_column(String(32))  # OK/NEEDS_BROWSER/BLOCKED/...
    error: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_job_count: Mapped[int | None] = mapped_column(Integer)
    correction: Mapped[str | None] = mapped_column(Text)  # where live site disagreed with CSV
    last_note: Mapped[str | None] = mapped_column(Text)  # adapter's coverage note from last run

    jobs: Mapped[list["Job"]] = relationship(back_populates="company")


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("company_name", "job_id", name="uq_jobs_company_jobid"),
        Index("ix_jobs_active_posted", "is_active", "posted_date"),
        Index("ix_jobs_updated", "updated_at", "id"),  # change-feed cursor
        # default Jobs list sort reads one page from this index instead of sorting every row
        Index("ix_jobs_active_sort", "is_active", "sort_date", "id"),
        Index("ix_jobs_active_first_seen", "is_active", "first_seen_at"),  # "new since" count
        # covers /jobs/facets: the dropdown counts never read the table itself
        Index(
            "ix_jobs_facets",
            "is_active",
            "country",
            "city",
            "workplace_type",
            "employment_type",
            "source_platform",
            "company_name",
        ),
        # covers /analytics: scans active jobs per country without reading description pages
        Index(
            "ix_jobs_analytics",
            "is_active",
            "country",
            "posted_date",
            "company_name",
            "role_title",
            "department",
            "experience_min_years",
            "experience_max_years",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    company_name: Mapped[str] = mapped_column(String(255))
    job_id: Mapped[str] = mapped_column(String(512))

    role_title: Mapped[str | None] = mapped_column(String(512))
    department: Mapped[str | None] = mapped_column(String(255))
    team: Mapped[str | None] = mapped_column(String(255))

    posted_date: Mapped[date | None] = mapped_column(Date)
    # posted_date, or the day first seen when the source gives none (SQLite VIRTUAL column,
    # migration e3a9c4b7d2f1): the never-empty key the Jobs list sorts on
    sort_date: Mapped[date | None] = mapped_column(
        Date, Computed("COALESCE(posted_date, date(first_seen_at))", persisted=False)
    )
    posted_date_raw: Mapped[str | None] = mapped_column(String(255))
    closing_date: Mapped[date | None] = mapped_column(Date)
    closing_date_raw: Mapped[str | None] = mapped_column(String(255))

    location_raw: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(255))
    state: Mapped[str | None] = mapped_column(String(255))
    country: Mapped[str | None] = mapped_column(String(255))
    workplace_type: Mapped[str | None] = mapped_column(String(16))  # remote/hybrid/onsite

    employment_type: Mapped[str | None] = mapped_column(String(64))
    experience_raw: Mapped[str | None] = mapped_column(String(255))
    experience_min_years: Mapped[float | None] = mapped_column(Float)
    experience_max_years: Mapped[float | None] = mapped_column(Float)

    salary_raw: Mapped[str | None] = mapped_column(String(512))
    salary_min: Mapped[float | None] = mapped_column(Float)
    salary_max: Mapped[float | None] = mapped_column(Float)
    salary_currency: Mapped[str | None] = mapped_column(String(8))
    salary_period: Mapped[str | None] = mapped_column(String(16))

    description_text: Mapped[str | None] = mapped_column(Text)
    description_html: Mapped[str | None] = mapped_column(Text)
    apply_url: Mapped[str | None] = mapped_column(Text)
    source_platform: Mapped[str | None] = mapped_column(String(64))
    source_url: Mapped[str | None] = mapped_column(Text)
    files_dir: Mapped[str | None] = mapped_column(Text)  # relative to data_dir
    attachments: Mapped[list | None] = mapped_column(JSON)  # [{"url", "file", "error"}]
    content_hash: Mapped[str | None] = mapped_column(String(64))  # detects edited postings

    first_seen_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Last time anything a downstream consumer cares about changed: created, content edited,
    # closed or reopened (NOT bumped when a job is merely seen again). Drives GET /feed/jobs.
    updated_at: Mapped[datetime | None] = mapped_column(DateTime)

    company: Mapped[Company] = relationship(back_populates="jobs")


class ScrapeRun(Base):
    __tablename__ = "scrape_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))  # discover / scrape / import
    trigger: Mapped[str] = mapped_column(String(32))  # cli / api / schedule
    scope: Mapped[str | None] = mapped_column(String(255))  # company name or null=all
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    # running -> done | failed | interrupted (stopped or crashed; resumable, see checkpoint.py)
    status: Mapped[str] = mapped_column(String(32), default="running")

    # Checkpoint / resume state (see jobhunt/checkpoint.py)
    planned: Mapped[list | None] = mapped_column(JSON)  # company ids this run must cover
    options: Mapped[dict | None] = mapped_column(JSON)  # concurrency, cache_ttl: reused on resume
    pid: Mapped[int | None] = mapped_column(Integer)  # process currently working on the run
    host: Mapped[str | None] = mapped_column(String(255))  # machine that process runs on
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime)  # refreshed every ~30 s
    resume_count: Mapped[int] = mapped_column(Integer, default=0)
    companies_attempted: Mapped[int] = mapped_column(Integer, default=0)
    companies_ok: Mapped[int] = mapped_column(Integer, default=0)
    companies_failed: Mapped[int] = mapped_column(Integer, default=0)
    jobs_seen: Mapped[int] = mapped_column(Integer, default=0)
    jobs_new: Mapped[int] = mapped_column(Integer, default=0)
    jobs_closed: Mapped[int] = mapped_column(Integer, default=0)
    jobs_updated: Mapped[int] = mapped_column(Integer, default=0)

    errors: Mapped[list["RunError"]] = relationship(back_populates="run")


class CompanyRun(Base):
    """One row per company attempted in a scrape run: the history behind /analytics/scrape.

    Written by checkpoint.record_company() as each company finishes (it is also the resume
    checkpoint: a resumed run skips companies that already have a row). Runs from before this table existed are backfilled from the live
    snapshots (with durations) or scrape.log (status only, duration NULL) by jobhunt.run_history.
    """

    __tablename__ = "company_runs"
    __table_args__ = (
        UniqueConstraint("run_id", "company_id", name="uq_company_runs_run_company"),
        Index("ix_company_runs_company_finished", "company_id", "finished_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("scrape_runs.id"), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    company_name: Mapped[str] = mapped_column(String(255))
    adapter: Mapped[str | None] = mapped_column(String(64))
    platform: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))  # OK / FAILED / BLOCKED
    jobs: Mapped[int | None] = mapped_column(Integer)  # jobs returned (OK only)
    jobs_new: Mapped[int | None] = mapped_column(Integer)
    jobs_closed: Mapped[int | None] = mapped_column(Integer)
    # Per-company outcome detail (NULL on rows written before 2026-12-10 or backfilled):
    # complete = the adapter read the whole board (closing jobs is only allowed then);
    # continuing = open jobs seen again; reactivated = closed jobs seen again;
    # updated = seen-again jobs whose content changed; listing_only = jobs stored without a
    # detail request (already known, too old, or the host asked us to slow down);
    # closing_skipped = why vanished jobs were not closed even though the fetch succeeded.
    complete: Mapped[bool | None] = mapped_column(Boolean)
    jobs_continuing: Mapped[int | None] = mapped_column(Integer)
    jobs_reactivated: Mapped[int | None] = mapped_column(Integer)
    jobs_updated: Mapped[int | None] = mapped_column(Integer)
    jobs_listing_only: Mapped[int | None] = mapped_column(Integer)
    closing_skipped: Mapped[str | None] = mapped_column(Text)
    duration_s: Mapped[float | None] = mapped_column(Float)  # NULL = not recorded (log backfill)
    requests: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    source: Mapped[str] = mapped_column(String(16))  # run / snapshot / log


class RunError(Base):
    __tablename__ = "run_errors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("scrape_runs.id"), index=True)
    company_name: Mapped[str | None] = mapped_column(String(255))
    url: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime)

    run: Mapped[ScrapeRun] = relationship(back_populates="errors")


class NewJobEvent(Base):
    """One row per job first seen in a run, so 'what's new' is queryable per run."""

    __tablename__ = "new_job_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("scrape_runs.id"), index=True)
    job_pk: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class ResumeProfile(Base):
    """One uploaded resume and what the LLM read from it (jobhunt/resume). Not tied to a user yet.

    `parsed` holds the LLM's facts + inferred layers exactly as validated; `computed` holds the
    numbers Python derived from them. Both are JSON so the schema can grow without migrations;
    `schema_version` says which shape a row has.
    """

    __tablename__ = "resume_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(512))
    # Experiments while the parser is being tuned; a user_id column joins this once auth lands.
    is_test: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    file_sha256: Mapped[str] = mapped_column(String(64), index=True)
    file_path: Mapped[str] = mapped_column(Text)  # relative to data_dir
    media_type: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))  # uploaded / extracting / ok / failed
    error: Mapped[str | None] = mapped_column(Text)
    # set by the last extraction; NULL until the resume has been extracted
    model: Mapped[str | None] = mapped_column(String(128))
    schema_version: Mapped[int | None] = mapped_column(Integer)
    parsed: Mapped[dict | None] = mapped_column(JSON)
    computed: Mapped[dict | None] = mapped_column(JSON)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)  # includes reasoning_tokens
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)  # model's hidden thinking
    cost_usd: Mapped[float | None] = mapped_column(Float)  # estimate from public prices
    duration_s: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    extracted_at: Mapped[datetime | None] = mapped_column(DateTime)
