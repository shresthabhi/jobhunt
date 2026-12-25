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
    text,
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
        Index("ix_jobs_active_company", "is_active", "company_id"),  # open jobs per company
        # open jobs without a description (scrape health); lets the count skip reading any text
        Index(
            "ix_jobs_missing_text",
            "is_active",
            "company_id",
            sqlite_where=text("coalesce(description_text, '') = ''"),
            postgresql_where=text("coalesce(description_text, '') = ''"),
        ),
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
    # day the employer last edited the posting while it stayed open (storage._edits); None = never
    # seen edited. Unlike updated_at it ignores closing, reopening and changes on our side.
    edited_date: Mapped[date | None] = mapped_column(Date)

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


class JobEvent(Base):
    """The history of one job: a row each time it opens, is edited, closes or reopens. Rows are
    only ever added. Starts 2026-12-24; earlier jobs have no "opened" row (see first_seen_at)."""

    __tablename__ = "job_events"
    __table_args__ = (
        Index("ix_job_events_job", "job_pk", "id"),
        Index("ix_job_events_run", "run_id", "kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_pk: Mapped[int] = mapped_column(ForeignKey("jobs.id"))
    run_id: Mapped[int] = mapped_column(ForeignKey("scrape_runs.id"))
    kind: Mapped[str] = mapped_column(String(16))  # opened / edited / closed / reopened
    created_at: Mapped[datetime] = mapped_column(DateTime)
    changes: Mapped[dict | None] = mapped_column(JSON)  # {field: [before, after]}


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


# --- job matching (jobhunt/matching) -------------------------------------------------------
# Timestamps are naive UTC (util.utcnow) like every other table; match_day is the one local date.
# Scores are Float in 0..1, rounded to 3 decimals before storing.


class MatchConfig(Base):
    """One distinct scoring config, stored once and never deleted: the record of which numbers
    produced a run. `hash` is the SHA-256 of the config's canonical JSON."""

    __tablename__ = "match_configs"

    hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    body: Mapped[dict] = mapped_column(JSON)  # the checked config
    raw_text: Mapped[str] = mapped_column(Text)  # scoring.yaml as read, comments included
    created_at: Mapped[datetime] = mapped_column(DateTime)  # when the first run using it was made


class MatchRun(Base):
    """One scoring of all active jobs against one resume, run in a child process."""

    __tablename__ = "match_runs"
    __table_args__ = (Index("ix_match_runs_resume_day", "resume_id", "match_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resume_profiles.id", ondelete="CASCADE"))
    match_day: Mapped[date] = mapped_column(Date)  # local date the run was created
    reason: Mapped[str] = mapped_column(String(16))  # manual / config_change (later after_scrape)
    status: Mapped[str] = mapped_column(String(16), index=True)  # queued/running/ok/failed
    stage: Mapped[str | None] = mapped_column(String(128))  # progress text while running
    error: Mapped[str | None] = mapped_column(Text)  # set when failed; 'interrupted' if it died
    config_hash: Mapped[str] = mapped_column(ForeignKey("match_configs.hash"))
    embedding_model: Mapped[str] = mapped_column(String(128))
    resume_schema_version: Mapped[int | None] = mapped_column(Integer)
    resume_extracted_at: Mapped[datetime | None] = mapped_column(DateTime)
    pid: Mapped[int | None] = mapped_column(Integer)  # null until Popen returns
    active_jobs: Mapped[int | None] = mapped_column(Integer)  # set in run step 2
    shortlisted: Mapped[int | None] = mapped_column(Integer)  # set in run step 3
    tier_a: Mapped[int | None] = mapped_column(Integer)  # counts below are set when ok
    tier_b: Mapped[int | None] = mapped_column(Integer)
    tier_c: Mapped[int | None] = mapped_column(Integer)
    new_in_run: Mapped[int | None] = mapped_column(Integer)
    new_in_day: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class MatchResult(Base):
    """One shortlisted job's scores in one run. Job fields are joined from `jobs` when read."""

    __tablename__ = "match_results"
    __table_args__ = (Index("ix_match_results_run_tier_score", "run_id", "tier", "score"),)

    run_id: Mapped[int] = mapped_column(
        ForeignKey("match_runs.id", ondelete="CASCADE"), primary_key=True
    )
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), primary_key=True)
    tier: Mapped[str] = mapped_column(String(1))  # A / B / C
    score: Mapped[float] = mapped_column(Float)  # weighted score
    title_score: Mapped[float] = mapped_column(Float)
    title_overlap: Mapped[float] = mapped_column(Float)
    title_emb: Mapped[float] = mapped_column(Float)  # rescaled embedding part
    matched_resume_title: Mapped[str] = mapped_column(String(255))
    req_score: Mapped[float] = mapped_column(Float)  # no text: scoring.yaml no_description_score
    # null when the requirements text names no dictionary skill (else sum / max(found, min_count))
    req_keyword: Mapped[float | None] = mapped_column(Float)
    # null when the resume has no experience entries, or the requirements text is empty
    req_embedding: Mapped[float | None] = mapped_column(Float)
    skills_matched: Mapped[list] = mapped_column(JSON)
    skills_missing: Mapped[list] = mapped_column(JSON)
    exp_score: Mapped[float] = mapped_column(Float)
    exp_min: Mapped[float | None] = mapped_column(Float)  # null when unknown
    exp_max: Mapped[float | None] = mapped_column(Float)  # null when unknown or open-ended
    # stated / description / title_level / similar_titles / unknown
    exp_source: Mapped[str] = mapped_column(String(16))
    recency_score: Mapped[float] = mapped_column(Float)
    age_days: Mapped[int | None] = mapped_column(Integer)  # null when the job has no date
    new_in_run: Mapped[bool] = mapped_column(Boolean)  # always false for tier C
    new_in_day: Mapped[bool] = mapped_column(Boolean)


class MatchFirstSeen(Base):
    """The first time a job was matched (tier A or B) for a resume. Inserted only, never
    updated: a job is "new" on the day of its first match and never again for that resume."""

    __tablename__ = "match_first_seen"
    __table_args__ = (Index("ix_match_first_seen_resume_day", "resume_id", "first_matched_on"),)

    resume_id: Mapped[int] = mapped_column(
        ForeignKey("resume_profiles.id", ondelete="CASCADE"), primary_key=True
    )
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), primary_key=True)
    first_matched_on: Mapped[date] = mapped_column(Date)  # that run's match_day (local)
    first_matched_at: Mapped[datetime] = mapped_column(DateTime)  # that run's finished_at (UTC)
    run_id: Mapped[int] = mapped_column(ForeignKey("match_runs.id"))
    score: Mapped[float] = mapped_column(Float)
    tier: Mapped[str] = mapped_column(String(1))
