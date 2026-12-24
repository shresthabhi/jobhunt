# `backend/jobhunt/models.py`

**Source:** [models.py](../../../../backend/jobhunt/models.py)
**In one sentence:** Defines the database tables (companies, jobs, scrape runs, per-company run history, run errors, new-job events, uploaded resumes, and the four job-matching tables) as Python classes.

## What it does

Each class here is one table in the database, described with SQLAlchemy's ORM (object-relational mapper: code reads and writes rows as Python objects). The actual tables are created and changed by Alembic *migrations* (versioned schema-change scripts in `backend/`), which must match these classes.

A rule runs through the whole file: **every scraped field is nullable**. If a source does not state something (a salary, a posting date), it is stored as NULL, never guessed.

This page gives a short description of each column. For the full design (why each table exists, indexes, how they relate, and query patterns) see [database-design.md](../../../database-design.md).

## Where it fits

- **Depends on:** [db.py](db.md) `Base`.
- **Used by:** nearly every module: [scrape.py](scrape.md), [checkpoint.py](checkpoint.md), [storage.py](storage.md), [planner.py](planner.md), [reports.py](reports.md), [run_history.py](run_history.md), [seed.py](seed.md), [manual_import.py](manual_import.md), [discover.py](discover.md), [adapters/runner.py](adapters/runner.md), and the [API](api/README.md).
- API response shapes for these rows are in [schemas.py](schemas.md).
- The four matching tables are written by [matching/launcher.py](matching/launcher.md) and [matching/run.py](matching/run.md), and read by [api/matches.py](api/matches.md).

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

### `JobEvent` → `job_events`
The history of one job: `kind` is `opened`, `edited`, `closed` or `reopened`, with the run and the changed fields. Written by [storage.py](storage.md), served by `GET /jobs/{id}/history`.

### `NewJobEvent` → `new_job_events`
One row per job first seen in a run, so "what's new in run N" is a simple query (used for `new_jobs/run_{id}.csv`). Columns: `run_id`, `job_pk` (the `jobs.id`), `created_at`.

### Job matching tables

Written by the [matching package](matching/README.md). Conventions: timestamps are naive UTC like every other table, except `match_day`, a local date (the backend machine's `date.today()`) because "today" means the user's day. Every score column is in 0..1 and rounded to 3 decimals before storing; the four scores are rounded before the tier is decided, so the stored values are the ones the tier was decided on. Text columns with a fixed set of values are `String(16)` with the values in a comment; there are no CHECK constraints. Deleting a resume deletes its runs, their results and its `match_first_seen` rows (`ON DELETE CASCADE`; foreign keys are on in [db.py](db.md)); no endpoint deletes resumes today.

#### `MatchConfig` → `match_configs`
One row per distinct scoring config, never deleted: the record of which numbers produced a run.

| column | meaning |
|---|---|
| `hash` | primary key; SHA-256 of the config's canonical JSON (see [matching/config.py](matching/config.md)) |
| `body` | the checked config (JSON) |
| `raw_text` | `scoring.yaml` exactly as read, comments included |
| `created_at` | when the first run using it was created |

#### `MatchRun` → `match_runs`
One scoring of all active jobs against one resume, run in a child process. Indexes: `ix_match_runs_resume_day` (`resume_id`, `match_day`) and one on `status`.

| column | meaning |
|---|---|
| `id` | primary key (the "run id") |
| `resume_id` | FK `resume_profiles.id`, `ON DELETE CASCADE` |
| `match_day` | local date the run was created |
| `reason` | `manual` or `config_change` (an earlier `ok` run of this resume that day used another config); later `after_scrape` |
| `status` | `queued` → `running` → `ok` or `failed` |
| `stage` | progress text while running (for example `embedding titles 640/26425`); null otherwise |
| `error` | set when `failed`: the error text, `stopped (SIGTERM)`, `stopped (Ctrl-C)`, or `interrupted` when its process died |
| `config_hash` | FK `match_configs.hash`: the config the run used |
| `embedding_model` | copied from the config at start |
| `resume_schema_version`, `resume_extracted_at` | the resume's `schema_version` and `extracted_at` when the run was created |
| `pid` | the child process; null until it has started |
| `active_jobs`, `shortlisted` | set in run steps 2 and 3 |
| `tier_a`, `tier_b`, `tier_c`, `new_in_run`, `new_in_day` | counts, set when `ok` |
| `created_at`, `started_at`, `finished_at` | timing (`started_at` when the child claims the run; `finished_at` on `ok` or `failed`) |

#### `MatchResult` → `match_results`
One row per shortlisted job per run (jobs below the title bar are not stored). Primary key (`run_id`, `job_id`); `run_id` FK `match_runs.id` `ON DELETE CASCADE`, `job_id` FK `jobs.id`. Index `ix_match_results_run_tier_score` (`run_id`, `tier`, `score`). Job fields (company, title, location, `workplace_type`) are joined from `jobs` when read, not copied.

| column | meaning |
|---|---|
| `tier` | `A`, `B` or `C` |
| `score` | weighted score; sorts jobs inside a tier |
| `title_score`, `title_overlap`, `title_emb` | title score and its two parts (word overlap, rescaled embedding cosine) for the best resume title |
| `matched_resume_title` | the resume title that gave the best title score |
| `req_score` | requirements score; 0 when nothing could be measured |
| `req_keyword` | keyword part; null only when the job's requirements text names no dictionary skill at all (see below) |
| `req_embedding` | embedding part; null when the resume has no experience entries or the job's requirements text is empty |
| `skills_matched`, `skills_missing` | JSON lists of skill names found in the job's requirements text that the resume has / lacks |
| `exp_score` | experience score; the config's `neutral_score` when `exp_source` is `unknown` |
| `exp_min`, `exp_max` | the job's years band; null when unknown (`exp_max` also null when open-ended) |
| `exp_source` | where the band came from: `stated`, `description`, `title_level`, `similar_titles` or `unknown` |
| `recency_score` | recency score |
| `age_days` | days from the job's `sort_date` to `match_day`, not below 0; null when the job has no date |
| `new_in_run` | first matched (tier A/B) for this resume in this run; always false for tier C |
| `new_in_day` | first matched for this resume on this run's `match_day`; always false for tier C |

#### `MatchFirstSeen` → `match_first_seen`
The first time a job was matched (tier A or B) for a resume. Inserted only, never updated: a job is "new" on the day of its first match and never again for that resume. Primary key (`resume_id`, `job_id`); `resume_id` FK `resume_profiles.id` `ON DELETE CASCADE`. Index `ix_match_first_seen_resume_day` (`resume_id`, `first_matched_on`).

| column | meaning |
|---|---|
| `resume_id`, `job_id` | which resume and job |
| `first_matched_on` | the first matching run's `match_day` (local date) |
| `first_matched_at` | that run's `finished_at` (UTC) |
| `run_id` | FK `match_runs.id`: the run that first matched it |
| `score`, `tier` | its weighted score and tier (`A` or `B`) in that run |

## Gotchas and limits

- Jobs are unique by company **name** plus job id, not company id.
- `trigger` is documented in a comment as `cli / api / schedule`; it is whatever the `--trigger` argument of [scrape.py](scrape.md) received.
- Times are naive UTC (see [util.py](util.md)).
- `MatchResult.req_keyword` is null only when the job's requirements text names no dictionary skill; with one or more, `scores.keyword_score` divides by `max(skills found, min_skill_count)` (see [matching/scores.py](matching/scores.md)). The design document first said "null when fewer than `min_skill_count`"; the code follows the notebook.
- `ResumeProfile` (`resume_profiles`, uploaded resumes and their parsed data) is defined in the same file but has no section on this page yet.
