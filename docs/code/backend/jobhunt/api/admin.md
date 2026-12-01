# `backend/jobhunt/api/admin.py`

**Source:** [admin.py](../../../../../backend/jobhunt/api/admin.py)
**In one sentence:** The admin endpoints: list and inspect companies, list and inspect scrape/discovery runs, start/resume/cancel scrapes, watch live progress, and read the scheduler's state.

## What it does

This router is what the admin console (the React frontend) uses to operate the scraper. It does no scraping itself. It reads the `companies`, `jobs`, `scrape_runs` and `run_errors` tables, and hands "start / resume / cancel" requests to [launcher.py](launcher.md), which runs the actual scrape as a separate process.

"Run" here means one row of `scrape_runs`: one execution of discovery (`kind = "discover"`) or of a scrape (`kind = "scrape"`) over some set of companies. Scrape runs are checkpointed (see [checkpoint.py](../checkpoint.md)): if the process dies, the run becomes `interrupted` and can be resumed with only its unfinished companies.

## Where it fits

- Mounted by [main.py](../main.md).
- Uses [launcher.py](launcher.md) (start/resume/cancel, `child`, `active_run`, `log_file`), [scheduler.py](scheduler.md) (`window_config`, `status`, `next_run`), [checkpoint.py](../checkpoint.md) (`is_alive`, `NotResumable`), [live.py](../live.md) (`read_snapshot`, `from_log`), the adapter registry (`ADAPTERS` in [adapters/registry.py](../adapters/registry.md)).
- Response models from [schemas.py](../schemas.md): `CompanyOut`, `CompanyDetail`, `RunOut`, `RunDetail`, `RunErrorOut`, `ScrapeRequest`, `ScrapeStatus`, `ScheduleOut`.
- Tables: `companies`, `jobs` (counts only), `scrape_runs`, `run_errors`.

## Endpoints

| Method + path | Parameters | Returns | Errors |
|---|---|---|---|
| `GET /companies` | `status` (repeatable; discovery status such as `OK`, `FAILED`), `adapter` (repeatable; adapter tag), `q` (substring of name or sector, case-insensitive) | List of `CompanyOut`, ordered by name, each with `active_jobs` (count of its open jobs) | none |
| `GET /companies/{company_id}` | `company_id` (path) | `CompanyDetail` with `active_jobs` and `recent_errors` (last 10 `run_errors` rows whose `company_name` matches) | `404 company not found` |
| `GET /runs` | `limit` (1-500, default 50), `kind` (`scrape` / `discover` / `import`) | List of `RunOut`, newest first | none |
| `GET /runs/{run_id}` | `run_id` (path) | `RunDetail`: the run plus all its `run_errors`, oldest first | `404 run not found` |
| `GET /scrape/live` | `run_id` (optional; default = the live run, else the latest scrape run) | `{run, source, state, running, api_child_pid}`; see below | `404 run not found` (only when `run_id` is given) |
| `GET /scrape` | none | `ScrapeStatus`: `running`, `pid`, `started_at`, `run`, `log_file`, `message` | none |
| `POST /scrape` | JSON body `ScrapeRequest` (optional): `companies` (exact names; empty = all), `adapters` (tags), `concurrency` (1-16, default 8). Unknown fields are rejected. | `202` + `ScrapeStatus` with `message: "scrape started"` | `422 unknown companies: [...]`; `422 unknown adapters: [...]; known: [...]`; `409` with the reason if any scrape is already running |
| `POST /runs/{run_id}/resume` | `run_id` (path) | `202` + `ScrapeStatus` with `message: "run N resumed"` | `409` if not resumable (no such run, `done`/`cancelled`, no company plan) or still running |
| `POST /runs/{run_id}/cancel` | `run_id` (path) | `RunOut` of the run after the cancel | `404` if no such run |
| `GET /schedule` | none | `ScheduleOut`: `enabled`, `window_start`, `window_end`, `chunk_minutes`, `timezone`, `next_run_at`, `due_now`, `due_minutes`, `skipped`, `next_up`, `lanes` | `500` if `config.yaml` has an invalid window (end not after start) |

## Functions and classes

### `_active_counts(session) -> dict[int, int]`
- **What it does:** `{company_id: number of active jobs}` with one grouped query.
- **Side effects:** read-only.

### `list_companies(status, adapter, q, session) -> list[CompanyOut]`
- `GET /companies`. Filters combine with AND; values within `status` or `adapter` combine with OR.

### `get_company(company_id, session) -> CompanyDetail`
- `GET /companies/{id}`. Recent errors are matched by company **name**, not id (that is how `run_errors` stores them).

### `list_runs(limit, kind, session) -> list[ScrapeRun]`
- `GET /runs`.

### `get_run(run_id, session) -> RunDetail`
- `GET /runs/{id}`.

### `_status(session, message=None) -> ScrapeStatus`
- **What it does:** builds the "is a scrape running?" answer used by `GET /scrape` and after start/resume.
- `running` is true if this API has a live child **or** the DB has a live run. `pid` is this API's child only. `started_at` is the child's start time, else the live run's. `log_file` is the path of `api_scrape.log`.

### `scrape_live(run_id, session) -> dict`
- `GET /scrape/live`: per-company progress of a run.
- `state` comes from `live.read_snapshot(run_id)` (a JSON file the scrape process rewrites every second, including companies in flight) or, if there is none, `live.from_log(...)` (rebuilt from `scrape.log`, finished companies only).
- `source`: `"live"`, `"log"`, or `"none"` (only the run totals are known).
- `running`: `checkpoint.is_alive(run)`, but forced to `false` when the live snapshot reports itself `stale`.
- `api_child_pid`: pid of a child this API started, if any.
- Returns `{"run": None, "source": "none", "state": None, "running": False}` if there are no scrape runs at all.

### `scrape_status(session) -> ScrapeStatus`
- `GET /scrape`.

### `start_scrape(req, session) -> ScrapeStatus`
- `POST /scrape`. Validates company names against the `companies` table and adapter tags against the registry, then calls `launcher.start(trigger="api", ...)`. A manual scrape runs alone, so this returns 409 while any scrape (API, scheduler or terminal) is running.
- **Side effects:** spawns a scrape process.

### `resume_run(run_id, session) -> ScrapeStatus`
- `POST /runs/{id}/resume`. Calls `launcher.resume`. Both `NotResumable` and `AlreadyRunning` become 409. Interrupted runs are also resumed automatically within a minute while the API runs (see [scheduler.py](scheduler.md)); this endpoint is mainly for `failed` runs or for doing it now.

### `cancel_run(run_id, session) -> ScrapeRun`
- `POST /runs/{id}/cancel`. Calls `launcher.cancel` (marks the run `cancelled`, sends SIGTERM if the process is on this machine), then re-reads the run.
- **Notes:** a run that is already `done` or `cancelled` is returned unchanged with HTTP 200; there is no error for "nothing to cancel".

### `get_schedule() -> ScheduleOut`
- `GET /schedule`. `enabled` is the `JOBHUNT_SCHEDULER_ENABLED` setting; window fields are null when `config.yaml` has no window.

## Data in and out

- **Reads:** `companies` (all columns via `CompanyOut`/`CompanyDetail`), `jobs.company_id`/`jobs.is_active` (counts), `scrape_runs`, `run_errors`; live snapshot files and `scrape.log` via [live.py](../live.md); `config.yaml` via the scheduler.
- **Writes:** only indirectly via the launcher (`scrape_runs` status on cancel/resume; new runs are created by the child process).

## Gotchas and limits

- Starting a scrape returns as soon as the process is launched; the new run row is created by the child a moment later, so the `run` field in the 202 response may still be null.
- `POST /scrape` with an empty body (or no body) scrapes **all** companies.
- Company names in `POST /scrape` must match exactly (the launcher passes `--exact`).
