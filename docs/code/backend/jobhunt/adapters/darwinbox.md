# `backend/jobhunt/adapters/darwinbox.py`

**Source:** [darwinbox.py](../../../../../backend/jobhunt/adapters/darwinbox.py)
**In one sentence:** Fetches jobs from Darwinbox candidate portals through their JSON API, and reports a clear error when Cloudflare blocks it.

## What it does

Darwinbox is an HR suite whose recruiting module hosts career portals at `{tenant}.darwinbox.in` or `.com`. The portal's web page calls a JSON API: a POST that lists jobs 10 per page, newest first, and a GET per job that returns the full job, including the description (`jd`).

The request and response shapes come from browser captures made during discovery. Since 2026-11-27 Cloudflare (a protection service in front of the site) answers every plain HTTP request to `/ms/candidateapi/*` with a 403 "you have been blocked" page. The adapter detects this and raises an `AdapterError` saying so; it does not try to get around the block. Because of this it has no live test fixture, recorded in the class attribute `unverified_reason`.

There is no server-side country filter; all jobs are fetched.

## Where it fits

- Picked by [registry.py](registry.md) when `platform == "Darwinbox"` and `board_token` is set.
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md).
- Uses [base.py](base.md) parsers and `PoliteClient` ([crawl/polite.py](../crawl/polite.md)).
- `unverified_reason` is a class attribute other tooling can read (for example fixture/health checks); it does not change fetching.

## Functions and classes

### Constants
- `PAGE = 10` (the size the portal itself requests), `MAX_PAGES = 100`.
- `PERIODS`: `annual`/`yearly` -> year, `monthly` -> month, `hourly` -> hour.

### `_company_id(company) -> str`
The portal's `companyId`: from `?companyId=` in `api_endpoint`, else `/candidatev2/{id}/` in `careers_url` (ignoring the value "error"), else `"main"`. Tenants hosting several companies use a specific id (e.g. HFCL).

### `_check(r, url)`
Raises `AdapterError`: a specific Cloudflare message for a 403 whose body mentions Cloudflare, or a generic one for any other non-200.

### `_epoch_date(value, tz_name) -> date | None`
Converts epoch **seconds** to a date in the tenant's time zone (e.g. Asia/Kolkata). Returns `None` when no time zone is given, because the timestamps are midnight / end of day local time and would give the wrong day in UTC.

### `_blank(v)`
`True` for `None`, `""`, `"0"`, `0`.

### `class DarwinboxAdapter`
`name = "darwinbox"`; `unverified_reason`; sets `last_note`.

#### `can_handle(company)`
`platform == "Darwinbox"` and `board_token` set.

#### `async fetch_jobs(company, client) -> list[RawJob]`
1. `board_token` must be the tenant host (`[a-z0-9-]+.darwinbox.in|com`), else `AdapterError`.
2. List pages 1..100: `POST https://{host}/ms/candidateapi/job/alljobs?companyId={cid}` with `{"companyId", "page", "sort_option": "new", "limit": 10}`; stop when a page returns fewer than 10.
3. Per job: `GET https://{host}/ms/candidateapi/job/{id}?companyId={cid}` (`detail=True`); `message.job` is the detail; failures leave `detail=None`.
4. Robots refusals become `AdapterError`.
5. `last_note`: `"companyId=...; N jobs (no server-side country filter used)"`.

#### `normalize(raw, company) -> Job`
Each field is looked up by a list of candidate keys, detail first then listing, skipping blanks.

## Data in and out

| Job field | Source |
|---|---|
| `job_id` | `id` |
| `role_title` | `title`, `designation_display_name`, `designation_name` |
| `department` | `department_name_only`, `department`, `department_name` |
| `posted_date` | `posted_on`, else `job_posting.careers.from`, epoch seconds in detail `timezone` |
| `closing_date` | `job_posting.careers.to`, same rule |
| `*_raw` dates | the raw epoch value as text |
| `location_raw` | `officelocations_without_area` or `tool_tip_locations` (list joined with "; "), else `locations` |
| `workplace_type` | remote if `is_remote` is 1/true, else from location text |
| `country` | parsed, else `country` field |
| `employment_type` | `emp_type_name`, else `emp_type` |
| experience | listing `experience_from`/`experience_to` (structured); else a detail display string "8 - 15 Years" |
| salary | `salary_min`/`salary_max` as numbers, `salary_currency`, `salary_range` (raw), `salary_timeframe` -> period |
| `description_html` | detail `jd` |
| `source_url`, `apply_url` | `https://{host}/ms/candidatev2/{cid}/careers/jobDetails/{id}` |

Left null: `team`.

## Gotchas and limits

- Currently blocked by Cloudflare (HTTP 403) for plain HTTP clients; every run is expected to fail with that message.
- `MAX_PAGES = 100` (1,000 jobs) ends the loop silently, without marking the run partial; see report.
- Dates are null when the detail record has no `timezone` (for example when the detail request failed).
