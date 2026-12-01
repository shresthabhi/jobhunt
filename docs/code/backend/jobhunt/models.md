# `backend/jobhunt/models.py`

**Source:** [models.py](../../../../backend/jobhunt/models.py)
**In one sentence:** Defines the six database tables (companies, jobs, scrape runs, per-company run history, run errors, new-job events) as Python classes.

## What it does

Each class here is one table in the database, described with SQLAlchemy's ORM (object-relational mapper: code reads and writes rows as Python objects). The actual tables are created and changed by Alembic *migrations* (versioned schema-change scripts in `backend/`), which must match these classes.

A rule runs through the whole file: **every scraped field is nullable**. If a source does not state something (a salary, a posting date), it is stored as NULL, never guessed.

This page gives a short description of each column. For the full design (why each table exists, indexes, how they relate, and query patterns) see [database-design.md](../../../database-design.md).

## Where it fits

- **Depends on:** [db.py](db.md) `Base`.
- **Used by:** nearly every module: [scrape.py](scrape.md), [checkpoint.py](checkpoint.md), [storage.py](storage.md), [planner.py](planner.md), [reports.py](reports.md), [run_history.py](run_history.md), [seed.py](seed.md), [manual_import.py](manual_import.md), [discover.py](discover.md), [adapters/runner.py](adapters/runner.md), and the [API](api/README.md).
- API response shapes for these rows are in [schemas.py](schemas.md).

## Tables

### `Company` → `companies`
One row per company from the input CSV.

| column | meaning |
|---|---|
| `id` | primary key |
| `name` | company name, unique |
| `slug` | URL-safe unique short name; folder name under `data/jobs/` |
| `sector`, `technology_focus`, `website`, `careers_url` | descriptive data from the CSV (`careers_url` may be corrected by discovery) |
| `csv_platform`, `csv_board_token`, `csv_api_endpoint`, `csv_verification_status`, `csv_confidence`, `csv_notes` | what the input CSV **claimed**, kept so corrections can be audited |
| `detected_platform` | job platform (ATS) found live by discovery |
| `board_token` | the company's identifier on that platform (e.g. a Greenhouse board name; for Workday `host\|tenant\|site`) |
| `api_endpoint` | the job API URL found by discovery |
| `evidence` | what discovery saw that proves the platform |
| `adapter_tag` | name of the adapter used in the last scrape |
| `status` | last outcome: `OK`, `FAILED`, `BLOCKED`, or a discovery status such as `NEEDS_BROWSER` |
| `error` | the last error text |
| `checked_at` | when discovery last checked it |
| `last_run_at` | when a scrape last attempted it |
| `last_success_at` | when a scrape last succeeded |
| `last_job_count` | distinct jobs seen in the last successful scrape |
| `correction` | where the live site disagreed with the CSV |
| `last_note` | the adapter's coverage note from the last run (e.g. "closing skipped: …") |

Relationship: `jobs` (all its `Job` rows).

### `Job` → `jobs`
One row per job posting ever seen. Unique on (`company_name`, `job_id`).

| column | meaning |
|---|---|
| `id` | primary key |
| `company_id`, `company_name` | owning company (id is indexed; the name is part of the unique key) |
| `job_id` | the source's own id for the posting |
| `role_title`, `department`, `team` | as stated by the source |
| `posted_date`, `posted_date_raw` | parsed date and the original text |
| `closing_date`, `closing_date_raw` | application deadline, parsed and original |
| `location_raw`, `city`, `state`, `country` | original location text and its parsed parts |
| `workplace_type` | `remote`, `hybrid` or `onsite` |
| `employment_type` | e.g. full-time, contract |
| `experience_raw`, `experience_min_years`, `experience_max_years` | experience requirement, original and parsed |
| `salary_raw`, `salary_min`, `salary_max`, `salary_currency`, `salary_period` | pay, original and parsed |
| `description_text`, `description_html` | the job description as plain text and as original HTML |
| `apply_url`, `source_url` | where to apply; where the data came from |
| `source_platform` | the platform label (e.g. "Darwinbox (manual import)") |
| `files_dir` | the job's folder, relative to the data directory |
| `attachments` | JSON list `[{"url", "file", "error"}]` of downloaded JD files |
| `content_hash` | SHA-256 of the normalised fields; a change means the posting was edited |
| `first_seen_at`, `last_seen_at` | first and latest run that saw it |
| `is_active` | false once the job is detected as closed |
| `updated_at` | last time something a downstream consumer cares about changed: created, edited, closed or reopened (not when merely seen again). Drives `GET /feed/jobs` |

Indexes: `ix_jobs_active_posted` (`is_active`, `posted_date`); `ix_jobs_updated` (`updated_at`, `id`) for the change-feed cursor; `ix_jobs_analytics` (a *covering* index over `is_active`, `country`, `posted_date`, `company_name`, `role_title`, `department`, experience min/max) so `/analytics` can scan active jobs without reading the large description columns.

### `ScrapeRun` → `scrape_runs`
One row per run of discovery, scraping or manual import.

| column | meaning |
|---|---|
| `id` | primary key (the "run id") |
| `kind` | `discover`, `scrape` or `import` |
| `trigger` | `cli`, `api` or `schedule` |
| `scope` | label of what it covered (company names, "batch 3/9", "auto fast: …"); NULL = all |
| `started_at`, `finished_at` | timing |
| `status` | `running` → `done`, `failed`, `interrupted` (resumable) or `cancelled`; see [checkpoint.py](checkpoint.md) |
| `planned` | JSON list of company ids this run must cover |
| `options` | JSON `{concurrency, cache_ttl}`, reused on resume |
| `pid`, `host` | process id and machine currently working on it |
| `heartbeat_at` | refreshed about every 30 s while running |
| `resume_count` | how many times it was resumed |
| `companies_attempted`, `companies_ok`, `companies_failed` | company counters |
| `jobs_seen`, `jobs_new`, `jobs_closed`, `jobs_updated` | job counters |

Relationship: `errors` (its `RunError` rows).

### `CompanyRun` → `company_runs`
One row per company attempted in a scrape run: the history behind `/analytics/scrape`, the planner's statistics, and the **resume checkpoint** (a resumed run skips companies that already have a row). Written by `checkpoint.record_company`; older runs are back-filled by [run_history.py](run_history.md). Unique on (`run_id`, `company_id`); indexed on (`company_id`, `finished_at`) and on `finished_at`.

| column | meaning |
|---|---|
| `run_id`, `company_id`, `company_name` | which run and company |
| `adapter`, `platform` | adapter used and detected platform |
| `status` | `OK`, `FAILED` or `BLOCKED` |
| `jobs`, `jobs_new`, `jobs_closed` | job counts (for `OK`) |
| `duration_s` | seconds taken; NULL = not recorded (log back-fill) |
| `requests` | HTTP requests made |
| `error` | error text |
| `started_at`, `finished_at` | timing |
| `source` | where the row came from: `run` (live), `snapshot` or `log` (back-fill) |

### `RunError` → `run_errors`
Error messages for a run: one per failed company, plus run-level reasons (stopped, crashed, aborted). Columns: `run_id`, `company_name` (NULL for run-level), `url`, `error`, `created_at`.

### `NewJobEvent` → `new_job_events`
One row per job first seen in a run, so "what's new in run N" is a simple query (used for `new_jobs/run_{id}.csv`). Columns: `run_id`, `job_pk` (the `jobs.id`), `created_at`.

## Gotchas and limits

- Jobs are unique by company **name** plus job id, not company id.
- `trigger` is documented in a comment as `cli / api / schedule`; it is whatever the `--trigger` argument of [scrape.py](scrape.md) received.
- Times are naive UTC (see [util.py](util.md)).
