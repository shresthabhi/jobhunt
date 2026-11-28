from datetime import date, datetime
from typing import Literal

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
    track_status: str
    notes: str | None
    applied_on: date | None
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


class JobPage(BaseModel):
    items: list[JobSummary]
    total: int
    page: int
    page_size: int


TrackStatus = Literal["new", "saved", "applied", "interviewing", "rejected", "offer"]


class JobPatch(BaseModel):
    """Only fields present in the request body are changed; send null to clear notes/applied_on."""

    model_config = ConfigDict(extra="forbid")

    track_status: TrackStatus | None = None
    notes: str | None = None
    applied_on: date | None = None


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


class RunDetail(RunOut):
    errors: list[RunErrorOut] = []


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


class SavedSearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    filters: dict


class SavedSearchPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=255)
    filters: dict | None = None


class SavedSearchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    filters: dict
    created_at: datetime


class ScheduleOut(BaseModel):
    enabled: bool
    daily_time: str | None
    timezone: str | None
    next_run_at: datetime | None


CompanyDetail.model_rebuild()
