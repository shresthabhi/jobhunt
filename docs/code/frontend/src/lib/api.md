# `frontend/src/lib/api.ts`

**Source:** [api.ts](../../../../../frontend/src/lib/api.ts)
**In one sentence:** the one place the console makes API requests, plus TypeScript descriptions of every response shape it reads.

## What it does

`api()` wraps the browser's `fetch`: it prefixes the path with `/api` (which the Vite dev server
forwards to the backend, see [vite.config.ts](../../vite.config.md)), sends JSON, turns any non-2xx
response into a JavaScript `Error` with a readable message, and parses the JSON body. `send()` is the
same for requests with a method and body (only `POST /scrape` uses it today).

The rest of the file is types: they describe what the backend returns so the TypeScript compiler
can catch typos in field names. They mirror the backend's Pydantic schemas
([schemas.md](../../../backend/jobhunt/schemas.md)) by hand; nothing generates or checks them against
the backend at runtime.

## Where it fits

- Imported by [App](../App.md) and every page under [pages/](../pages/).
- Talks to routers documented under [backend/jobhunt/api/](../../../backend/jobhunt/api/).

## Functions and classes

### `api<T>(path, init?) -> Promise<T>`
- **What it does:** `fetch('/api' + path)` with header `Content-Type: application/json` (merged with
  any headers passed in `init`).
- **Inputs:** `path` such as `/jobs?page=1`; optional `init` (method, body, headers).
- **Returns:** parsed JSON typed as `T`; `undefined` for HTTP 204 (no content).
- **Side effects:** one network request.
- **Notes:** on error it reads the body; if it is JSON with a `detail` field (FastAPI's error format)
  it uses that (stringified if it is not a string, as with 422 validation errors), and throws
  `Error("<status>: <detail>")`.

### `send<T>(method, path, body?) -> Promise<T>`
- **What it does:** `api()` with the given method and the body JSON-encoded (no body if `undefined`).

### Types

| Type | Endpoint | Notes |
|---|---|---|
| `Health` | `GET /health` | `status`, `companies`, `jobs`, `active_jobs`. |
| `Company` | `GET /companies` | Identity, CSV vs detected platform, `board_token`, `api_endpoint`, `adapter_tag`, `status`, `error`, `correction`, `evidence`, timestamps, `last_job_count`, `active_jobs`, `last_note`. |
| `RunError` | inside run/company detail | One error row: `run_id`, `company_name`, `url`, `error`, `created_at`. |
| `CompanyDetail` | `GET /companies/{id}` | `Company` + `recent_errors`. |
| `Job` | `GET /jobs` items | Normalised job fields, `first_seen_at`, `last_seen_at`, `is_active`, `updated_at`, and `snippet` (search highlight). |
| `JobDetail` | `GET /jobs/{id}` | `Job` + raw date strings, descriptions (text/HTML), `source_url`, `files_dir`, `attachments`, `files` (name, size), company careers URL and sector. |
| `JobPage` | `GET /jobs` | `items`, `total`, `page`, `page_size`. |
| `Facet`, `Facets` | `GET /jobs/facets` | `{value, count}` lists for country, city, workplace, employment_type, platform, company; `value: null` = not stated. |
| `Run`, `RunDetail` | `GET /runs`, `GET /runs/{id}` | Run counters (`companies_ok`, `jobs_new`, `jobs_updated`, `jobs_closed`…); detail adds `errors`. The backend run also has checkpoint fields (planned, pid, heartbeat…) that this type does not list. |
| `ScrapeStatus` | `GET/POST /scrape` | `running`, `pid`, `started_at`, `run`, `log_file`, `message`. |
| `Schedule` | `GET /schedule` | Window, chunk size, timezone, `next_run_at`, `due_now`, `due_minutes`, `skipped` reasons, `next_up`, `lanes`. |
| `LiveRunning`, `LiveDone`, `LiveState`, `LiveResponse` | `GET /scrape/live` | In-flight and finished companies of a run, from the live snapshot file or rebuilt from the log (`source`). |
| `Named`, `Breakdown`, `Analytics` | `GET /analytics` | Counts by category, level, age, month, company concentration, coverage. |
| `Pct`, `HealthDay`, `HealthCell`, `CompanyHealth`, `ScrapeHealth` | `GET /analytics/scrape` | Daily stats, duration percentiles, per-company verdicts and 7-day history. |

### `TRANSITIONS`, `VERDICTS` (constants)
- **What they are:** ordered lists of the day-over-day transition names (`stayed_ok`, `recovered`,
  `new_ok`, `new_failed`, `regressed`, `still_failing`) and company verdicts (`regressed`, `flaky`,
  `recovered`, `new`, `still_failing`, `healthy`). Their order drives chart stacking and tab order in
  [ScrapeHealth](../pages/ScrapeHealth.md).

## Gotchas and limits

- No timeout, retry or authentication: requests go straight to the local backend.
- Types are hand-maintained; a backend field rename shows up only as `undefined` at runtime.
