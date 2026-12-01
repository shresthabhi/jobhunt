# `backend/jobhunt/adapters/freshteam.py`

**Source:** [freshteam.py](../../../../../backend/jobhunt/adapters/freshteam.py)
**In one sentence:** Reads a company's Freshteam careers site by scraping the job list page, then reading each job page's schema.org JobPosting data.

## What it does

Freshteam (by Freshworks) is an ATS (applicant tracking system: the software companies use to post jobs). Each company's careers site lives at `{subdomain}.freshteam.com/jobs`. There is no public JSON API in use here, so the adapter reads HTML.

Step one: load the list page and find each job card (a link with class `heading` pointing at `/jobs/{id}/...`). From the card it takes the title, the location line, the job-type line and two data attributes that hold a portal location and a remote flag. Some Freshteam themes show plain links without cards; then only the id and URL are kept and every field comes from the job page.

Step two: open each job page and extract its JSON-LD `JobPosting` (JSON-LD is a block of machine-readable data in the page that describes the job using the schema.org vocabulary). Posted date, closing date, employment type and description come from there. Location comes from the card, because the code notes the JSON-LD address has region and locality swapped on Freshteam.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Freshteam"` and `board_token` (the subdomain) is set; e.g. Ninjacart via [overrides.yaml](overrides.md).
- Called by [scrape.py](../scrape.md); output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses `job_posting` / `posting_location` from [schema_org.py](schema_org.md), `progress.stage` from [crawl/progress.py](../crawl/progress.md) to show "fetching job pages i/N" in the live view, and [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### `_ID` (constant)
- Regex that takes the job id from a `/jobs/{id}` or `/jobs/{id}/...` link.

### `FreshteamAdapter`
- `name = "freshteam"`.
- **`can_handle(company)`:** platform `"Freshteam"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - GET `https://{token}.freshteam.com/jobs`; non-200 raises `AdapterError`.
  - Collect cards (`a.heading[href^='/jobs/']`), or, if none, plain `/jobs/{id}/...` links.
  - If nothing was found and the page has neither "job-list" nor "Open Positions" in it, raises `AdapterError("no job list found ... (page layout changed?)")`. A page that has those markers but no jobs is treated as an empty board.
  - For each job, GET the job page and extract the JobPosting (or `None` if the page failed or has none).
  - Returns `RawJob(source_id=id, source_url=page URL, listing=card dict, detail=JobPosting dict)`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Pages:** `GET https://{board_token}.freshteam.com/jobs`; `GET https://{board_token}.freshteam.com/jobs/{id}/{slug}` per job.
- **Field mapping:**
  - `job_id` ← id from the link; `role_title` ← JSON-LD `title`, else card title.
  - Location ← card location text, else card `data-portal-location`; workplace `remote` if `data-portal-remote-location` is `"true"`. If there is no card location, the JSON-LD address is used. If no country was found but there is a portal location, the country is parsed from that.
  - `posted_date` / raw ← `datePosted`; `closing_date` / raw ← `validThrough`.
  - `employment_type` ← JSON-LD `employmentType` (if a string), else the card's job-type line.
  - `description_html` ← JSON-LD `description` (un-double-escaped); text derived.
  - `apply_url` and `source_url` ← job page URL; `source_platform` = `"Freshteam"`.
- **Left null:** department, team, salary; experience unless `finalize_job` finds it.

## Gotchas and limits

- One request per job page. Unlike most adapters, these requests are not marked `detail=True`, so they use the normal (shorter) cache lifetime.
- A failed job page still yields a job with only card data; the run is not marked partial.
- The adapter depends on Freshteam's HTML class names (`heading`, `job-title`, `location-info`).
