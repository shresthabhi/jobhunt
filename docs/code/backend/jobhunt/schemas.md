# `backend/jobhunt/schemas.py`

**Source:** [schemas.py](../../../../backend/jobhunt/schemas.py)
**In one sentence:** Defines the exact shape (fields and types) of the JSON the API sends and accepts.

## What it does

The database rows in [models.py](models.md) are not sent to clients directly. Instead the API converts them into these *Pydantic* models (Python classes that validate data and turn it into JSON). This controls which fields are public, gives each a type, and lets FastAPI publish an accurate schema at `/docs`.

Most classes use `from_attributes=True`, which means they can be built straight from a database row object.

## Where it fits

- **Used by:** [api/jobs.py](api/jobs.md) (`JobSummary`, `JobDetail`, `JobFile`, `JobPage`), [api/feed.py](api/feed.md) (builds its feed item from `JobSummary`), [api/admin.py](api/admin.md) (companies, runs, scrape status, schedule).
- **Depends on:** nothing in the project (only Pydantic).
- No database access, no files.

## Functions and classes

### `CompanyOut`
- One company for `GET /companies`: id, name, slug, sector, website, careers URL, `csv_platform`, detected platform, board token, API endpoint, adapter tag, status, error, correction, evidence, `checked_at`, `last_run_at`, `last_success_at`, `last_job_count`, plus `active_jobs` (filled by the API) and `last_note`.

### `CompanyDetail(CompanyOut)`
- Adds `recent_errors: list[RunErrorOut]` for `GET /companies/{id}`.

### `JobSummary`
- A job in list views: everything except the description bodies: ids, company, title, department, team, posted/closing date, location parts, workplace and employment type, experience, salary, `apply_url`, `source_platform`, `first_seen_at`, `last_seen_at`, `is_active`, `updated_at`.
- `snippet`: for search results, a short piece of text around the match with matched words wrapped in `⟦ ⟧`.

### `JobFile`
- A stored file in a job's folder: `name`, `size` (bytes).

### `JobDetail(JobSummary)`
- One full job: adds `posted_date_raw`, `closing_date_raw`, `description_text`, `description_html`, `source_url`, `files_dir`, `attachments`, `files: list[JobFile]`, `company_careers_url`, `company_sector`.
- **Notes:** `description_html` is scraped HTML; the comment warns to sanitise it before rendering in a browser.

### `JobPage`
- A page of results: `items`, `total`, `page`, `page_size`.

### `RunErrorOut`
- One `run_errors` row: id, run id, company name, URL, error, `created_at`.

### `RunOut`
- One scrape run: id, kind, trigger, scope, start/finish, status, the six counters, `heartbeat_at` (last sign of life) and `resume_count` (times resumed after a stop or crash).

### `RunDetail(RunOut)`
- Adds `errors: list[RunErrorOut]`.

### `ScrapeRequest`
- Body of `POST /scrape`: `companies` (exact names; empty = all), `adapters` (e.g. `["workday"]`), `concurrency` (1-16, default 8). Unknown fields are rejected (`extra="forbid"`).

### `ScrapeStatus`
- Reply about a scrape process: `running`, `pid`, `started_at`, `run`, `log_file`, `message`.

### `ScheduleOut`
- The scheduler's state for `GET /schedule`: `enabled`, window start/end (`"HH:MM"`), `chunk_minutes`, `timezone`, `next_run_at`, `due_now` (companies still due today), `due_minutes` (their estimated total), `skipped` (reason → count), `next_up` (first companies in queue order with reason and lane), `lanes` (due count per lane).

### `CompanyDetail.model_rebuild()`
- Resolves the forward reference to `RunErrorOut`, which is defined after `CompanyDetail`.
