# `backend/jobhunt/adapters/greenhouse.py`

**Source:** [greenhouse.py](../../../../../backend/jobhunt/adapters/greenhouse.py)
**In one sentence:** Reads all jobs of a company's Greenhouse job board with one request to Greenhouse's public board API.

## What it does

Greenhouse is a widely used ATS (applicant tracking system: the software companies use to post jobs). Each company has a public "board" identified by a short token, such as `stripe`. Greenhouse offers a public read-only API that returns every open job on a board, including the full description, in a single response when asked with `content=true`.

This adapter makes that one request, keeps each job item as-is, and then converts each item into the shared `Job` format. Location needs a little care: some boards put only a work model ("Hybrid") in the location field and the actual place in a custom field, so the adapter looks there when the main field has no recognisable place.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Greenhouse"` and a `board_token` is set (from discovery or [overrides.yaml](overrides.md)).
- Called by [scrape.py](../scrape.md) through `fetch_jobs` and `normalize`; output goes through `finalize_job` in [base.py](base.md) and is saved by [storage.py](../storage.md).
- Uses the polite HTTP client from [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### `GreenhouseAdapter`
- `name = "greenhouse"`.
- **`can_handle(company) -> bool`:** true when the platform is `"Greenhouse"` and `board_token` is set.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - **What it does:** GETs the board API and returns one `RawJob` per job (`source_id` = Greenhouse job id, `source_url` = `absolute_url`, `listing` = the job object).
  - **Side effects:** one HTTP request (cached and rate-limited by the client).
  - **Errors:** any status other than 200 raises `AdapterError("HTTP {status} from {url}")`.
- **`normalize(raw, company) -> Job`:** maps fields as described below.

## Data in and out

- **Endpoint:** `GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true` → `{"jobs": [...]}`. No paging: the whole board comes back at once.
- **Field mapping:**
  - `job_id` ← `id`; `role_title` ← `title`; `department` ← name of the first entry in `departments`.
  - `posted_date` / `posted_date_raw` ← `first_published` (when the post went live; the code notes that `updated_at` is not a posting date and is not used).
  - `closing_date` / `closing_date_raw` ← `application_deadline`.
  - Location ← `location.name`, parsed with `parse_location`. If that yields no city and no country, the first `metadata` entry whose name contains "location" (e.g. "Job Posting Location") is used instead (a list value is joined with "; "); the workplace type found from the original field is kept.
  - `employment_type` ← the first `metadata` entry whose name contains "employment type", if it is a string.
  - `description_html` ← `content`, un-double-escaped (Greenhouse escapes its HTML twice); `description_text` derived from it.
  - `apply_url` and `source_url` ← `absolute_url`; `source_platform` = `"Greenhouse"`.
- **Left null:** `team`, salary fields, explicit experience (filled later only if `finalize_job` finds it in the title/description).

## Gotchas and limits

- A board with many jobs returns one large response; there is no paging and no cap.
- Only the first department is kept.
- Greenhouse "metadata" fields are custom per company; only names containing "location" or "employment type" are used.
