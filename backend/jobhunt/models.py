"""ORM models. Every scraped field is nullable: unknown data is stored as NULL, never guessed."""

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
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
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    company_name: Mapped[str] = mapped_column(String(255))
    job_id: Mapped[str] = mapped_column(String(512))

    role_title: Mapped[str | None] = mapped_column(String(512))
    department: Mapped[str | None] = mapped_column(String(255))
    team: Mapped[str | None] = mapped_column(String(255))

    posted_date: Mapped[date | None] = mapped_column(Date)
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

    # Personal tracking
    track_status: Mapped[str] = mapped_column(String(32), default="new")
    notes: Mapped[str | None] = mapped_column(Text)
    applied_on: Mapped[date | None] = mapped_column(Date)

    company: Mapped[Company] = relationship(back_populates="jobs")


class ScrapeRun(Base):
    __tablename__ = "scrape_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))  # discover / scrape
    trigger: Mapped[str] = mapped_column(String(32))  # cli / api / schedule
    scope: Mapped[str | None] = mapped_column(String(255))  # company name or null=all
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(32), default="running")
    companies_attempted: Mapped[int] = mapped_column(Integer, default=0)
    companies_ok: Mapped[int] = mapped_column(Integer, default=0)
    companies_failed: Mapped[int] = mapped_column(Integer, default=0)
    jobs_seen: Mapped[int] = mapped_column(Integer, default=0)
    jobs_new: Mapped[int] = mapped_column(Integer, default=0)
    jobs_closed: Mapped[int] = mapped_column(Integer, default=0)
    jobs_updated: Mapped[int] = mapped_column(Integer, default=0)

    errors: Mapped[list["RunError"]] = relationship(back_populates="run")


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


class SavedSearch(Base):
    __tablename__ = "saved_searches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    filters: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)
