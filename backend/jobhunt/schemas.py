from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class CompanyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    sector: str | None
    website: str | None
    careers_url: str | None
    csv_platform: str | None
    detected_platform: str | None
    board_token: str | None
    api_endpoint: str | None
    adapter_tag: str | None
    status: str | None
    error: str | None
    correction: str | None
    evidence: str | None
    checked_at: datetime | None
    last_run_at: datetime | None
    last_success_at: datetime | None
    last_job_count: int | None
    active_jobs: int | None = None
    last_note: str | None = None


class CompanyDetail(CompanyOut):
    recent_errors: list["RunErrorOut"] = []


class JobSummary(BaseModel):
    """List view: everything except the description bodies."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    company_name: str
    job_id: str
    role_title: str | None
    department: str | None
    team: str | None
    posted_date: date | None
    closing_date: date | None
    location_raw: str | None
    city: str | None
    state: str | None
    country: str | None
    workplace_type: str | None
    employment_type: str | None
    experience_raw: str | None
    experience_min_years: float | None
    experience_max_years: float | None
    salary_raw: str | None
    salary_min: float | None
    salary_max: float | None
    salary_currency: str | None
    salary_period: str | None
    apply_url: str | None
    source_platform: str | None
    first_seen_at: datetime
    last_seen_at: datetime
    is_active: bool
    updated_at: datetime | None = None
    edited_date: date | None = None  # the employer last edited the open posting on this day
    snippet: str | None = None  # search hit context; matches wrapped in ⟦ ⟧


class JobFile(BaseModel):
    name: str
    size: int


class JobDetail(JobSummary):
    posted_date_raw: str | None
    closing_date_raw: str | None
    description_text: str | None
    description_html: str | None  # scraped HTML: sanitize before rendering
    source_url: str | None
    files_dir: str | None
    attachments: list | None
    files: list[JobFile] = []
    company_careers_url: str | None = None
    company_sector: str | None = None


class JobEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: str  # opened / edited / closed / reopened
    created_at: datetime
    run_id: int
    changes: dict | None  # {field: [before, after]}


class JobPage(BaseModel):
    items: list[JobSummary]
    total: int
    page: int
    page_size: int


class RunErrorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int
    company_name: str | None
    url: str | None
    error: str
    created_at: datetime


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    trigger: str
    scope: str | None
    started_at: datetime
    finished_at: datetime | None
    status: str
    companies_attempted: int
    companies_ok: int
    companies_failed: int
    jobs_seen: int
    jobs_new: int
    jobs_updated: int
    jobs_closed: int
    heartbeat_at: datetime | None = None  # last sign of life from the run's process
    resume_count: int = 0  # times the run was picked up again after a stop / crash


class CompanyRunOut(BaseModel):
    """One company's outcome in a run. `complete` False = partial fetch (nothing was closed);
    continuing = open jobs seen again, reactivated = closed jobs seen again, listing_only =
    jobs stored without a detail request. Outcome fields are null on rows from before
    2026-12-10 and on failed companies."""

    model_config = ConfigDict(from_attributes=True)

    company_name: str
    adapter: str | None
    status: str
    complete: bool | None
    jobs: int | None
    jobs_new: int | None
    jobs_continuing: int | None
    jobs_reactivated: int | None
    jobs_updated: int | None
    jobs_closed: int | None
    jobs_listing_only: int | None
    closing_skipped: str | None
    error: str | None
    duration_s: float | None


class RunDetail(RunOut):
    errors: list[RunErrorOut] = []
    companies: list[CompanyRunOut] = []


class ScrapeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    companies: list[str] = []  # exact company names; empty = all companies
    adapters: list[str] = []  # e.g. ["workday"]
    concurrency: int = Field(8, ge=1, le=16)


class ScrapeStatus(BaseModel):
    running: bool
    pid: int | None = None
    started_at: datetime | None = None
    run: RunOut | None = None
    log_file: str | None = None
    message: str | None = None


class ScheduleOut(BaseModel):
    enabled: bool
    window_start: str | None  # "HH:MM" in `timezone`
    window_end: str | None
    chunk_minutes: float | None
    timezone: str | None
    next_run_at: datetime | None
    due_now: int = 0  # companies the queue would still run today
    due_minutes: float = 0.0  # their estimated total time
    skipped: dict[str, int] = {}  # reason -> companies held back (done today, cooling down...)
    next_up: list[dict] = []  # first companies in queue order, with the reason and lane
    lanes: dict[str, int] = {}  # companies due per lane ('fast', 'slow')


CompanyDetail.model_rebuild()
