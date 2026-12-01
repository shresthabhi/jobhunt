# `backend/jobhunt/adapters/workable.py`

**Source:** [workable.py](../../../../../backend/jobhunt/adapters/workable.py)
**In one sentence:** Reads a company's Workable jobs from the public widget list, then fetches each job's details for the full description.

## What it does

Workable is an ATS (applicant tracking system: the software companies use to post jobs). It has a public "widget" endpoint that careers pages embed; it lists every open job with title, location and a short code, but not the full description. So the adapter does two steps: one request for the list, then one "detail" request per job to Workable's v2 jobs API, which returns the description, requirements and benefits.

The v2 API needs the account's text name (slug). Some companies are known only by a numeric widget id. In that case the adapter opens the first job's public page and reads the real account slug from its canonical link.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Workable"` and `board_token` is set (several companies get this via [overrides.yaml](overrides.md), e.g. Leena AI, Apna, Innovaccer).
- Called by [scrape.py](../scrape.md); output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses [crawl/polite.py](../crawl/polite.md); detail requests are marked `detail=True` so their cached copies are reused for longer.

## Functions and classes

### `TYPE` (constant)
- Maps Workable's detail `type` values (`full`, `part`, `contract`, `temporary`, `internship`) to standard employment types.

### `WorkableAdapter`
- `name = "workable"`.
- **`can_handle(company)`:** platform `"Workable"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - GET the widget list; non-200 raises `AdapterError`.
  - If the token is all digits and there are jobs, GET `https://apply.workable.com/j/{first shortcode}` and extract the slug from `apply.workable.com/{slug}/j/`; falls back to the token.
  - For each job, GET the v2 detail. A non-200 detail is not an error: the job is kept with `detail=None`.
  - Returns `RawJob(source_id=shortcode, source_url=url, listing=item, detail=detail-or-None)`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Endpoints:**
  - List: `GET https://apply.workable.com/api/v1/widget/accounts/{board_token}` → `{"jobs": [...]}` (no paging).
  - Detail: `GET https://apply.workable.com/api/v2/accounts/{slug}/jobs/{shortcode}`.
- **Field mapping:**
  - `job_id` ← `shortcode`; `role_title` ← list `title`.
  - `department` ← list `department`, or the first element of detail `department`.
  - `posted_date` / raw ← detail `published`, else list `published_on`.
  - Location ← list `city`, `state`, `country` joined with ", " and parsed; any part the parser did not recognise is filled directly from those list fields. Workplace ← detail `workplace`, or `remote` if list `telecommuting` or detail `remote` is true.
  - `employment_type` ← detail `type` via `TYPE`, else list `employment_type` normalised.
  - Experience ← `parse_experience(title, description text)`. Workable's own "experience" field is a seniority level, not years, so it is not used.
  - `description_html` ← detail `description` + `requirements` + `benefits`, joined with newlines; text derived from it.
  - `apply_url` ← list `application_url`; `source_url` ← list `url`; `source_platform` = `"Workable"`.
- **Left null:** closing date, salary, team.

## Gotchas and limits

- One request per job, so large boards take longer (the polite client rate-limits per host).
- If a detail request fails, the job is still returned without a description, and the run is not flagged partial. For a job already in the database, [storage.py](../storage.md) keeps the stored description and posted date when the new value is missing (its `KEEP_IF_MISSING` rule); a brand-new job is saved without them.
- If the detail's `department` were a plain string rather than a list, `[0]` would take only its first character. The code assumes it is a list; this is not verified here.
