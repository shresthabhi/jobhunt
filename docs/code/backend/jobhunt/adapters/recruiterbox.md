# `backend/jobhunt/adapters/recruiterbox.py`

**Source:** [recruiterbox.py](../../../../../backend/jobhunt/adapters/recruiterbox.py)
**In one sentence:** Reads a company's openings from Trakstar Hire (formerly Recruiterbox) through its public openings API, 50 at a time.

## What it does

Trakstar Hire, previously called Recruiterbox, is an ATS (applicant tracking system: the software companies use to post jobs). Company careers pages embed a widget that calls a public JSON API with the company's client name. The adapter calls the same API page by page (50 openings per page, using `offset` and `limit`) and stops on a short page or once it has as many openings as the API's reported total.

If it cannot get the full list, it fails the company for this run (raises an error with "(partial)" in the message) rather than saving an incomplete list. The API has no posting date, so `posted_date` always stays empty.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Trakstar Hire"` and `board_token` (the client name) is set; e.g. Exotel via [overrides.yaml](overrides.md).
- Called by [scrape.py](../scrape.md); output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### `PAGE = 50`, `MAX_PAGES = 40`
- Page size, and a guard of 40 pages (2,000 openings).

### `RecruiterboxAdapter`
- `name = "recruiterbox"`.
- **`can_handle(company)`:** platform `"Trakstar Hire"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - Loops pages 0..39; any non-200 raises `AdapterError`.
  - Reads `meta.total` and `objects` from each page; stops when a page has fewer than 50 objects or the running count reaches `total`.
  - If 40 pages pass without stopping, raises `AdapterError("more than 2000 openings; stopped (partial)")`.
  - If the final count is below `total`, raises `AdapterError("got N of T openings (partial)")`.
  - `source_id` = `id`; `source_url` = `hosted_url`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Endpoint:** `GET https://jsapi.recruiterbox.com/v1/openings?client_name={board_token}&offset={N}&limit=50` → `{"meta": {"total"}, "objects": [...]}`.
- **Field mapping:**
  - `job_id` ← `id`; `role_title` ← `title`; `team` ← `team`.
  - `closing_date` / raw ← `close_date`.
  - Location ← `location.city`, `location.state`, `location.country` joined with ", " and parsed; then each structured part, when present, replaces the parsed one (the API's own values are used as stated).
  - `employment_type` ← `position_type`.
  - `description_html` ← `description`; text derived.
  - `apply_url` and `source_url` ← `hosted_url`; `source_platform` = `"Trakstar Hire"`.
- **Left null:** `posted_date` (not provided), department, salary; experience unless `finalize_job` finds it.

## Gotchas and limits

- `allows_remote` is deliberately not mapped: the code notes it means remote work is allowed, not that the job is remote.
- The 40-page guard is a hard stop that fails the company; a board with more than 2,000 openings would never be saved.
