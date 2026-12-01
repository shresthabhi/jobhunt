# `backend/jobhunt/adapters/jazzhr.py`

**Source:** [jazzhr.py](../../../../../backend/jobhunt/adapters/jazzhr.py)
**In one sentence:** Reads a company's JazzHR careers site (`{sub}.applytojob.com/apply`) by scraping the job list and then each job page.

## What it does

JazzHR is an ATS (applicant tracking system: the software companies use to post jobs). Its careers sites are plain server-rendered HTML. The adapter loads the list page, finds each job link (which contains a job code of at least six letters/digits), then opens every job page.

Every JazzHR job page has a header with the title and labelled attributes (Location, Type, Department) and a `#job-description` block, so those are read directly. Some companies' pages also include a JSON-LD `JobPosting` block (machine-readable job data using the schema.org vocabulary) that gives the posted and closing dates; when it is missing, those dates stay empty.

JazzHR also has an "Experience" attribute, but it holds a level such as "Entry Level", not a number of years, so the adapter does not store it as experience.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "JazzHR"` and `board_token` (the subdomain) is set; e.g. Jar (`changejar`) via [overrides.yaml](overrides.md).
- Called by [scrape.py](../scrape.md); output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses `job_posting` from [schema_org.py](schema_org.md), `progress.stage` from [crawl/progress.py](../crawl/progress.md), and [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### `_CODE` (constant)
- Regex that takes the job code from `/apply/{code}/...` links.

### `_attr(tree, title) -> str | None`
- Returns the text of the element with `title="{title}"` inside `.job-attributes-container` on a job page (e.g. `title="Location"`), or `None`.

### `JazzHRAdapter`
- `name = "jazzhr"`.
- **`can_handle(company)`:** platform `"JazzHR"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - GET `https://{token}.applytojob.com/apply`; non-200 raises `AdapterError`.
  - For each `.list-group-item`, read the link in `.list-group-item-heading a`; keep unique codes with absolute URL and title.
  - If nothing was found and the page has neither "jobs-list" nor "list-group", raises `AdapterError` (layout changed). Otherwise an empty list is a valid empty board.
  - For each job, GET its page; if 200, build a detail dict: `title` (from `.job-header h2` or `h1`), `location`, `type`, `department` (via `_attr`), `description_html` (`#job-description` HTML), `ld` (JobPosting dict or `{}`).
  - Returns `RawJob(source_id=code, source_url=URL, listing=list item, detail=detail-or-None)`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Pages:** `GET https://{board_token}.applytojob.com/apply`; then each job URL from the list.
- **Field mapping:**
  - `job_id` ← code; `role_title` ← job-page title, else list title.
  - `department` ← "Department" attribute (stored as-is).
  - `posted_date` / raw ← JSON-LD `datePosted`; `closing_date` / raw ← JSON-LD `validThrough`.
  - Location ← "Location" attribute, parsed.
  - `employment_type` ← "Type" attribute, else JSON-LD `employmentType` (if a string).
  - `description_html` ← `#job-description`; text derived.
  - `apply_url` and `source_url` ← job URL; `source_platform` = `"JazzHR"`.
- **Left null:** team, salary; experience unless `finalize_job` finds it in title or description.

## Gotchas and limits

- One request per job page; these are not marked `detail=True`, so they use the normal cache lifetime.
- If a job page fails, the job is still returned with only its code, URL and title, and the run is not marked partial.
