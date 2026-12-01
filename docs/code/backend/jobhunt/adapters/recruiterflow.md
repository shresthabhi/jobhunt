# `backend/jobhunt/adapters/recruiterflow.py`

**Source:** [recruiterflow.py](../../../../../backend/jobhunt/adapters/recruiterflow.py)
**In one sentence:** Reads a company's Recruiterflow careers page by pulling the job list embedded in the page as JSON, then reading each job page's schema.org JobPosting data.

## What it does

Recruiterflow is an ATS (applicant tracking system: the software companies use to post jobs). Its careers pages (`recruiterflow.com/{company}/jobs`) contain the job list as a JavaScript assignment, `window.jobsList = {...}`, grouped by department. The adapter finds that text, decodes the JSON that follows it, and flattens it into one list with each job's department attached.

The list has title, location and type but no description. So the adapter then opens each job page, which carries JSON-LD `JobPosting` data (machine-readable job details using the schema.org vocabulary) with the description and posted date.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Recruiterflow"` and `board_token` is set.
- Called by [scrape.py](../scrape.md); output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses `job_posting` / `posting_location` from [schema_org.py](schema_org.md), `progress.stage` from [crawl/progress.py](../crawl/progress.md), and [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### `BASE`, `_MARK`
- `https://recruiterflow.com` and the text `window.jobsList =` that precedes the embedded JSON.

### `parse_jobs_list(html) -> list[dict] | None`
- **What it does:** Finds `window.jobsList =` in the page and decodes the JSON value that follows (reading just one JSON value, ignoring the rest of the script).
- **Returns:** a flat list of job dicts, each with a `department` key set to its group name; `None` if the marker is not in the page.
- **Notes:** the JSON shape is `{"department": [[name, [jobs]], ...]}`.

### `RecruiterflowAdapter`
- `name = "recruiterflow"`.
- **`can_handle(company)`:** platform `"Recruiterflow"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - GET `https://recruiterflow.com/{token}/jobs`; non-200 raises `AdapterError`; a page without `window.jobsList` raises `AdapterError` (layout changed).
  - For each job, the page URL is `https://recruiterflow.com/{apply_link}` if `apply_link` is set, else `{list URL}/{job_id}`. GET it and extract the JobPosting (or `None`).
  - Returns `RawJob(source_id=job_id, source_url=page URL, listing=job dict, detail=JobPosting)`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Pages:** `GET https://recruiterflow.com/{board_token}/jobs`; then each job page.
- **Field mapping:**
  - `job_id` ← `job_id`; `role_title` ← list `job_name`, else JSON-LD `title`; `department` ← group name.
  - Location ← list `details` (the location text shown on the card), else the JSON-LD address; workplace ← list `remote_type`.
  - `posted_date` / raw ← JSON-LD `datePosted`; `closing_date` / raw ← `validThrough`.
  - `employment_type` ← list `employment_type`.
  - `description_html` ← JSON-LD `description`; text derived.
  - `apply_url` and `source_url` ← job page URL; `source_platform` = `"Recruiterflow"`.
- **Left null:** team, salary; experience unless `finalize_job` finds it.

## Gotchas and limits

- One request per job page; not marked `detail=True`, so normal cache lifetime applies.
- A failed job page leaves that job without description or dates, and the run is not marked partial.
