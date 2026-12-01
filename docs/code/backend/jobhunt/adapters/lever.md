# `backend/jobhunt/adapters/lever.py`

**Source:** [lever.py](../../../../../backend/jobhunt/adapters/lever.py)
**In one sentence:** Reads a company's Lever job postings from Lever's public postings API, 100 at a time.

## What it does

Lever is an ATS (applicant tracking system: the software companies use to post jobs). Each company has a public postings list identified by a token. The public API returns postings as JSON in pages; this adapter asks for 100 at a time (`skip` / `limit`) and stops when a page comes back with fewer than 100.

Lever splits a posting's text into an opening description, several titled lists (e.g. "Responsibilities", "Requirements") and a closing section. The adapter stitches these back into one HTML description, with each list under an `<h3>` heading. Lever also provides structured salary data, which is used as given.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Lever"` and `board_token` is set.
- Called by [scrape.py](../scrape.md); output finalised by [base.py](base.md) `finalize_job` and saved by [storage.py](../storage.md).
- Uses [crawl/polite.py](../crawl/polite.md) for HTTP.

## Functions and classes

### `PAGE = 100`
- Page size requested from the API.

### `LeverAdapter`
- `name = "lever"`.
- **`can_handle(company)`:** platform `"Lever"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:** pages through the API until a short page. Each posting becomes a `RawJob` (`source_id` = posting `id`, `source_url` = `hostedUrl`). Any non-200 response raises `AdapterError`.
- **`normalize(raw, company) -> Job`:** maps fields as below.

## Data in and out

- **Endpoint:** `GET https://api.lever.co/v0/postings/{board_token}?mode=json&skip={N}&limit=100` → JSON array of postings.
- **Field mapping:**
  - `job_id` ← `id`; `role_title` ← `text`; `department` ← `categories.department`; `team` ← `categories.team`.
  - `posted_date` ← `createdAt` (epoch milliseconds; the code notes this is when the posting was created in Lever). `posted_date_raw` is the number as text.
  - Location ← `categories.location`, or all of `categories.allLocations` joined with "; ". Workplace type ← `workplaceType`. If no country was recognised and the posting's `country` is `"IN"`, country is set to India.
  - `employment_type` ← `categories.commitment`.
  - Salary ← `salaryRange` (`min`, `max`, `currency`, `interval` with the `per-` prefix removed, e.g. `per-year-salary` → `year-salary`). `salary_raw` ← `salaryDescriptionPlain`, or else the text form of the `salaryRange` object.
  - `description_html` ← `description` + each list as `<h3>title</h3><ul>items</ul>` + `additional`; text derived from it.
  - `apply_url` ← `applyUrl`; `source_url` ← `hostedUrl`; `source_platform` = `"Lever"`.
- **Left null:** closing date, experience (unless `finalize_job` finds it).

## Gotchas and limits

- The paging loop has no upper bound; it relies on Lever returning a short page at the end.
- When there is no `salaryDescriptionPlain`, `salary_raw` is Python's text form of the salary dict (e.g. `{'min': 10, 'max': 20, ...}`) rather than a human sentence.
- `salary_period` keeps whatever follows `per-` in Lever's `interval` value; it is not mapped to the plain `year`/`month`/`hour` words other adapters use.
