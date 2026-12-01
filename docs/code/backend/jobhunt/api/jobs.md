# `backend/jobhunt/api/jobs.py`

**Source:** [jobs.py](../../../../../backend/jobhunt/api/jobs.py)
**In one sentence:** Read-only endpoints to search and filter stored jobs, show one job with its saved files, list filter values with counts, and export matching jobs as CSV.

## What it does

This router serves the jobs that scrapes have stored. `GET /jobs` is a paged search: free-text search plus many filters, built by [query.py](query.md). `GET /jobs/{id}` returns one full job, its company's careers URL and sector, and the list of files saved for it on disk (for example the raw HTML or JSON a scrape stored, or a downloaded PDF job description). `GET /jobs/{id}/files/{name}` serves one of those files. `GET /jobs/facets` gives the values and counts that fill the frontend's filter dropdowns. `GET /export` streams every matching job as a CSV file.

Saved files were scraped from other websites, so they are untrusted. The file endpoint never lets the browser run them: HTML, SVG, JavaScript and XML are sent as plain text, and every file response carries `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox`.

## Where it fits

- Mounted by [main.py](../main.md).
- Filters, sorting, counting and search snippets come from [query.py](query.md).
- Response models `JobSummary`, `JobDetail`, `JobPage`, `JobFile` from [schemas.py](../schemas.md).
- Tables: `jobs`, `companies`; the full-text index `jobs_fts` (through query.py).
- Files: per-job folders under `<data_dir>/<jobs.files_dir>` (written by [storage.py](../storage.md)).

## Endpoints

| Method + path | Parameters | Returns | Errors |
|---|---|---|---|
| `GET /jobs` | All filters from [query.py](query.md) (`q`, `company`, `company_id`, `platform`, `country`, `city`, `workplace`, `employment_type`, `include_closed`, `posted_within_days`, `posted_after`, `seen_after`, `run_id`, `experience`, `has_salary`, `exclude`, `profile`, `sort`, `order`), plus `page` (>=1, default 1) and `page_size` (1-200, default 50) | `JobPage`: `items` (list of `JobSummary`, each with an optional `snippet`), `total`, `page`, `page_size` | `422` for invalid parameter values |
| `GET /jobs/facets` | `include_closed` (bool, default false) | `{country, city, workplace, employment_type, platform, company}`: each a list of `{value, count}`, largest first; `value: null` means "not stated on the source". City is capped at 100 entries. | none |
| `GET /jobs/{job_pk}` | `job_pk` (path; the internal job id) | `JobDetail` plus `company_careers_url`, `company_sector`, and `files` (list of `{name, size}`) | `404 job not found` |
| `GET /jobs/{job_pk}/files/{name}` | `job_pk`, `name` (path, may contain `/`) | The file. Active types (`.html .htm .xhtml .svg .js .mjs .xml`) as `text/plain; charset=utf-8`; others with a guessed type or `application/octet-stream` | `404 job not found` (no job, or job has no files folder); `404 file not found` (missing file, or a path escaping the job's folder) |
| `GET /export` | Same filters as `GET /jobs` (no paging), plus `include_description` (bool, default false) | Streaming CSV download named `jobs-YYYYMMDD.csv` | `422` for invalid parameter values |

## Functions and classes

### `router`, `_ACTIVE_TYPES`
- Router tagged `jobs`. `_ACTIVE_TYPES` is the set of file extensions that would run code or markup in a browser and are therefore served as plain text.

### `list_jobs(f, page, page_size, session) -> dict`
- **What it does:** builds the filtered query, counts all matches (`total`), sorts, fetches one page with OFFSET/LIMIT, and attaches a search snippet (a short excerpt of the description with matched words marked `⟦ ⟧`) when there was a text search.
- **Side effects:** read-only.

### `job_facets(include_closed, session) -> dict[str, list[dict]]`
- **What it does:** for each of country, city, workplace type, employment type, platform and company name, a `GROUP BY` with job counts, ordered by count (descending) then value. Only active jobs unless `include_closed`.

### `get_job(job_pk, session) -> JobDetail`
- **What it does:** loads the job, adds the company's careers URL and sector, and lists every file under the job's folder (recursively, sorted, names relative to the folder).
- **Side effects:** reads the filesystem.

### `get_job_file(job_pk, name, session)`
- **What it does:** resolves `<job folder>/<name>`, refuses anything that resolves outside the folder (path traversal such as `../`), and returns it with the safety headers.
- **Side effects:** reads one file.

### `_job_dir(job) -> Path | None`
- `<data_dir>/<job.files_dir>`, or `None` when the job has no `files_dir`.

### `EXPORT_COLUMNS`
- The CSV columns, in order: id, company_name, job_id, role_title, department, team, posted_date, posted_date_raw, closing_date, location_raw, city, state, country, workplace_type, employment_type, experience_raw, experience_min_years, experience_max_years, salary_raw, salary_min, salary_max, salary_currency, salary_period, apply_url, source_platform, source_url, first_seen_at, last_seen_at, updated_at, is_active. `description_text` is appended when `include_description=true`.

### `export_csv(f, include_description, session) -> StreamingResponse`
- **What it does:** same filters and sort as `GET /jobs`, no paging. Rows are streamed (fetched 500 at a time with `yield_per`) so a large export does not need to fit in memory. NULL values become empty cells.

## Data in and out

- **Reads:** `jobs` (all listed columns), `companies.careers_url`, `companies.sector`, `jobs_fts` (via query.py), files under `data/` per job.
- **Writes:** nothing. The module is read-only.

## Gotchas and limits

- `GET /jobs/{id}/files/...` reports `404 job not found` both when the job does not exist and when it exists but has no files folder.
- `page`/`page_size` use OFFSET paging: deep pages get slower, and results can shift if a scrape commits between page requests. Downstream services should use [feed.py](feed.md) instead.
- Facets ignore all other filters except `include_closed`.
- Personal tracking fields and saved searches were removed from this API; there are none here.
