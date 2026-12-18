# `backend/jobhunt/api/matches.py`

**Source:** [matches.py](../../../../../backend/jobhunt/api/matches.py)
**In one sentence:** Endpoints to check `scoring.yaml`, start a match run for a resume, follow its progress, and read its scored jobs and each day's newly matched jobs.

## What it does

Job matching scores every active job against one resume (see the [matching package](../matching/README.md)). This router is the API side of it:

- `GET /scoring-config` says whether `scoring.yaml` is valid right now, so the page can show a problem before the user clicks.
- `POST /resumes/{resume_id}/matches` creates a run and starts its child process through [matching/launcher.py](../matching/launcher.md), then returns at once (202). The page polls `GET /matches/{run_id}` (about every 2 seconds) while the run is `queued` or `running`, and shows `stage` as progress.
- `GET /resumes/{resume_id}/matches` lists a resume's runs grouped by match day.
- `GET /matches/{run_id}/results` and `GET /resumes/{resume_id}/new` page through results; their `.csv` twins return every row of the same filter as a CSV download.

The module imports only `matching.config` and `matching.launcher`, never `matching.vectors`, so the API process does not load the embedding model.

**Dead runs.** Before returning a run (`GET /matches/{run_id}`, `POST`, and each run in `GET /resumes/{resume_id}/matches`), the router calls `launcher.check`: a run that is `queued`/`running` but has no live process is marked `failed` with error `interrupted` first, so the page never waits on a dead run.

## Where it fits

- Mounted by [main.py](../main.md).
- Called by the frontend: [lib/matches](../../../frontend/src/lib/matches.md) and the [MatchRun page](../../../frontend/src/pages/MatchRun.md).
- Uses [matching/launcher.py](../matching/launcher.md) (`start`, `active_run`, `check`, `AlreadyRunning`) and [matching/config.py](../matching/config.md) (`load_config`, `ConfigError`).
- **DB tables:** `match_runs`, `match_results`, `match_first_seen`, `match_configs`, `resume_profiles`, `jobs` (read); writes go through the launcher (new run, config row, marking dead runs).
- **Files:** reads `scoring.yaml` (through `load_config`) on `GET /scoring-config`, `POST`, and every run detail (`config.is_current`).

## Endpoints

| Method + path | Parameters | Returns | Errors |
|---|---|---|---|
| `GET /scoring-config` | none | `{ok: true, hash}` or `{ok: false, error: "<key>: <message>"}` | none (a bad file is reported in the body, status 200) |
| `POST /resumes/{resume_id}/matches` | `resume_id` (path) | **202** with the new run, same body as `GET /matches/{run_id}` | `404 No such resume`; `409 Extract the resume first` (resume status is not `ok`); `400 <key>: <message>` (bad `scoring.yaml`, no run created); `409 a match is already running: resume <id>, run <id> (<stage or status>)` |
| `GET /resumes/{resume_id}/matches` | `resume_id` (path) | `{active_run_id, days: [{match_day, result_run_id, new_today, runs: [RunSummary]}]}` | `404 No such resume` |
| `GET /matches/{run_id}` | `run_id` (path) | run detail (below) | `404 No such run` |
| `GET /matches/{run_id}/results` | `tier` (repeatable, default `A` and `B`), `new` (only `run`), `remote` (bool, default false), `page` (>= 1, default 1), `page_size` (1-200, default 100) | `{total, page, page_size, items}` | `404 No such run`; `400 new must be 'run'`; `422` for invalid `page` / `page_size` |
| `GET /resumes/{resume_id}/new` | `day` (required, `YYYY-MM-DD`), `remote`, `page`, `page_size` (as above) | `{day, total, page, page_size, items}` | `404 No such resume`; `422` when `day` is missing or not a date, or paging is invalid |
| `GET /matches/{run_id}/results.csv` | `tier`, `new`, `remote` (as `/results`; no paging) | CSV file `match-run-<id>-tier-<tiers>[-new][-remote].csv` | as `/results` |
| `GET /resumes/{resume_id}/new.csv` | `day`, `remote` (as `/new`; no paging) | CSV file `resume-<id>-new-<YYYYMMDD>[-remote].csv` | as `/new` |

All error bodies are FastAPI's `{"detail": "<text>"}`.

### `RunSummary` (one run in a list)
`id`, `resume_id`, `match_day`, `reason` (`manual` or `config_change`), `status` (`queued`, `running`, `ok`, `failed`), `stage` (progress text, null when not running), `error` (`interrupted` for a run whose process died), `active_jobs`, `shortlisted`, `tier_a`, `tier_b`, `tier_c`, `new_in_run`, `new_in_day`, `config_hash`, `created_at`, `finished_at`, `duration_s` (`finished_at − started_at` in seconds, null until finished). Counts are null until the step that sets them (see [run.py](../matching/run.md)).

### Run detail (`GET /matches/{run_id}` and the `POST` response)
`RunSummary` plus `embedding_model`, `resume_schema_version`, `resume_extracted_at`, `started_at`, `resume_name` (the resume's file name, for the page header; null if the resume is gone) and `config: {hash, body, raw_text, is_current}`. `body` is the checked config the run used, `raw_text` the file as it was (comments included), and `is_current` is true when `scoring.yaml` now has the same hash (false if the file fails to load).

### Result items (`/results` and `/new`)
Every `match_results` column (`run_id`, `job_id`, `tier`, `score`, `title_score`, `title_overlap`, `title_emb`, `matched_resume_title`, `req_score`, `req_keyword`, `req_embedding`, `skills_matched`, `skills_missing`, `exp_score`, `exp_min`, `exp_max`, `exp_source`, `recency_score`, `age_days`, `new_in_run`, `new_in_day`; see [models.py](../models.md)) plus, joined from `jobs`, `company_name`, `role_title`, `location_raw`, `workplace_type`, `sort_date`, `apply_url`. `/new` items also have `first_matched_at`.

## Functions and classes

### `router`, `RESULT_COLUMNS`, `JOB_COLUMNS`
- Router tagged `matches`. `RESULT_COLUMNS` is every column of `match_results`; `JOB_COLUMNS` the job fields joined into result items.

### `scoring_config() -> dict`
- `GET /scoring-config`. Calls `load_config()`; never fails.

### `start_match(resume_id, session) -> dict`
- `POST /resumes/{resume_id}/matches`. Checks the resume exists and has status `ok`, calls `launcher.start`, and maps `ConfigError` to 400 and `AlreadyRunning` to 409.
- **Side effects:** inserts a `match_runs` row (and a `match_configs` row for a new config), starts a child process.

### `list_matches(resume_id, session) -> dict`
- `GET /resumes/{resume_id}/matches`.
- `active_run_id`: the live `queued`/`running` run of **any** resume (one match runs at a time), or null, so the page knows what to poll.
- `days`: newest `match_day` first; each day's `runs` newest first. `result_run_id` is the latest `ok` run of that day (the day's result; it is not stored), or null. `new_today` is the number of `match_first_seen` rows for this resume and day: jobs first matched that day, even if a later run that day dropped them. It is not the sum of the runs' `new_in_day`.
- **Side effects:** may mark dead runs `failed` (through `launcher.check`).

### `get_match(run_id, session) -> dict`
- `GET /matches/{run_id}`. The run detail. May mark the run `failed` / `interrupted` first.

### `match_results(run_id, tier, new, remote, page, page_size, session) -> dict`
- `GET /matches/{run_id}/results`: the run's stored (shortlisted) jobs.
- `tier`: repeat once per value (`?tier=A&tier=C`); without it, A and B. An unknown tier value matches nothing.
- `new=run`: only rows with `new_in_run`. "New today" is the separate `/new` endpoint.
- `remote=true`: only jobs whose `workplace_type` is `remote`.
- Order: tier, `score` descending, `recency_score` descending, `job_id`.

### `new_on_day(resume_id, day, remote, page, page_size, session) -> dict`
- `GET /resumes/{resume_id}/new`: every `match_first_seen` row of that resume and day (jobs first matched in tier A or B that day), with the scores of the run that first matched them (joined on that run's `match_results` row) and `first_matched_at`. No tier or "new" filter: every row is tier A or B and new by definition.
- Order: tier, `score` descending, `job_id`.

### `match_results_csv(run_id, tier, new, remote, session)` and `new_on_day_csv(resume_id, day, remote, session)`
- `GET /matches/{run_id}/results.csv` and `GET /resumes/{resume_id}/new.csv`: every row of the same query as the JSON endpoint (built by the same `_results_stmt` / `_new_stmt`, so the filters, rows and order are identical), streamed as CSV with no paging, as an attachment.
- Columns, in order (`CSV_FIELDS`): `tier`, `score`, `title_score`, `requirements_score`, `experience_score`, `recency_score`, `job_title`, `company`, `location`, `city`, `country`, `remote` (`yes` when `workplace_type` is `remote`, else `no`), `workplace_type`, `employment_type`, `department`, `apply_link` (`apply_url`, else the posting's `source_url`), `posting_url` (`source_url`), `posted_date`, `age_days`, `matched_resume_title`, `skills_matched` and `skills_missing` (joined with `; `), `requirements_keyword`, `requirements_embedding`, `job_experience_text` (`experience_raw`), `experience_band_min`, `experience_band_max`, `experience_band_source`, `salary` (`salary_raw`), `new_in_run`, `new_in_day` (`yes`/`no`), `job_id`. The `/new.csv` file adds `first_matched_at`.
- Unknown values are written empty. UTF-8 without a byte-order mark, like `GET /export`.

### Helpers
- `_resume(session, id)`, `_run(session, id)`: load or raise 404.
- `_summary(run)`: the `RunSummary` dict.
- `_current_hash()`: the hash of `scoring.yaml` now, or `None` if it fails to load.
- `_run_detail(session, run)`: `launcher.check`, then the summary plus the detail fields.
- `_page(session, stmt, page, page_size)`: counts all rows of the query, then returns one page with OFFSET/LIMIT.
- `_result_select(*extra)`: `match_results` columns plus job columns, joined on `jobs.id`.
- `_results_stmt(session, run_id, tier, new, remote, *extra)` and `_new_stmt(session, resume_id, day, remote, *extra)`: check the run or resume (404) and build the filtered, ordered query shared by each JSON endpoint and its CSV twin. `extra` adds columns (`CSV_JOB_EXTRA` for the CSV).
- `_csv_response(session, stmt, name, first_matched=False)`: streams the rows (500 at a time) through `csv.writer` as a `StreamingResponse` named `<name>.csv`.

## Gotchas and limits

- `GET /resumes/{resume_id}/matches` returns every run of the resume, with no paging.
- `POST` returns 202 before the child has done anything; the first poll usually shows `queued` or `starting`.
- There is no endpoint to stop or delete a match run.
