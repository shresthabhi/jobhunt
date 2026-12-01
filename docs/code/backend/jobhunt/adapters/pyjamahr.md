# `backend/jobhunt/adapters/pyjamahr.py`

**Source:** [pyjamahr.py](../../../../../backend/jobhunt/adapters/pyjamahr.py)
**In one sentence:** Fetches jobs from PyjamaHR's public careers API using the company's `company_uuid`.

## What it does

PyjamaHR is an Indian ATS (applicant tracking system: the software companies use to post jobs). Its public API at `api.pyjamahr.com/api/career/jobs/` lists a company's jobs, page by page via a `next` link, and a per-job endpoint returns the description and a few more fields.

The company is identified by a `company_uuid` found in the discovered `api_endpoint` or `careers_url`. Public job pages live at `jobs.pyjamahr.com/{company page slug}/{job slug}`; the company page slug is not in the API, so it must be supplied as `board_token` (a manual override). Without it, every job's `source_url` is the generic careers page.

## Where it fits

- Picked by [registry.py](registry.md) when `platform == "PyjamaHR"` and a `company_uuid` is found.
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md).
- Uses `PoliteClient` ([crawl/polite.py](../crawl/polite.md)), `progress.stage`, [base.py](base.md) helpers.

## Functions and classes

### Constants
`API = "https://api.pyjamahr.com/api/career/jobs"`, `MAX_PAGES = 50`, `_UUID` regex.

### `company_uuid(company) -> str | None`
The `company_uuid=` value from `api_endpoint`, else `careers_url`.

### `_num(v)`
Float or `None`.

### `class PyjamaHRAdapter`
`name = "pyjamahr"`.

#### `async fetch_jobs(company, client) -> list[RawJob]`
- List: start at `{API}/?company_uuid={uuid}`, follow `next` until it is empty; collects `results`, reads `count`. Non-200 -> `AdapterError`. If the loop runs 50 times without `next` running out, or fewer jobs than `count` are collected -> `AdapterError` "(partial)".
- Detail per job: `GET {API}/{id}/?company_uuid={uuid}` (`detail=True`).
- `source_url`: `https://jobs.pyjamahr.com/{board_token}/{slug}` when both exist, else `https://app.pyjamahr.com/careers?company_uuid={uuid}`.

#### `normalize(raw, company) -> Job`
Detail first, then listing.

## Data in and out

| Job field | Source |
|---|---|
| `job_id` | `id` |
| `role_title` | `title` |
| `department` | `department_name` |
| `closing_date` / `_raw` | detail `valid_through` |
| `location_raw` | `location`; country falls back to `country` |
| `workplace_type` | `workplace_type` normalised |
| `employment_type` | detail `job_type` |
| experience | `min_experience`, `max_experience` (raw "min-max years") |
| `description_html` | detail `description` |
| `apply_url` | `{source_url}/apply` for jobs.pyjamahr.com URLs, else `source_url` |

Left null: `posted_date` (`created_at` is a creation time, not a publish time), `team`. Salary is not mapped in the current code, although the module docstring says salary is used when the job marks it visible (see report).

## Gotchas and limits

- Without a `board_token` override, all jobs share one generic `source_url`.
- A company with exactly 50 list pages would be wrongly reported as partial (see report).
