# `backend/jobhunt/api/analytics.py`

**Source:** [analytics.py](../../../../../backend/jobhunt/api/analytics.py)
**In one sentence:** The `GET /analytics` endpoint: job-market breakdowns (job categories, seniority levels, posting age, monthly volume, company concentration) computed fresh from the database on every request.

## What it does

The analytics page in the admin console asks "what does the job market in the stored data look like?". This endpoint answers with counts, computed in Python from the active jobs each time it is called (nothing is pre-computed or stored).

**Scope.** Only active (open) jobs. By default only jobs in India (`country=India`); pass an empty `country` for all countries. An optional posted-date range narrows it further. A date range can only include jobs whose source published a posting date: undated jobs are not guessed into the range; they are counted and reported as `undated_excluded`. Optionally the N largest companies can be left out (`exclude_top`), so one huge employer does not dominate the picture.

**Classification.** Each job gets a **category** (e.g. engineering, sales) from its title and department, and a **level** (`Junior`, `Mid`, `Senior`, `Unclear`) from its title and stated experience, using [classify.py](../classify.md). For jobs still `Unclear`, the description is scanned for a "N years" statement: under 2 years -> Junior, under 6 -> Mid, else Senior (basis `description`). Those scans are cached in memory per job, keyed by the job's `content_hash`, so the description is re-read only when the job changed.

## Where it fits

- Mounted by [main.py](../main.md).
- Uses [classify.py](../classify.md) (`category`, `level`, `exp_from_text`, `OTHER`).
- Reads `jobs` and `companies`.
- Shares the `analytics` tag with [scrape_health.py](scrape_health.md) (`GET /analytics/scrape`).

## Endpoints

| Method + path | Parameters | Returns | Errors |
|---|---|---|---|
| `GET /analytics` | `country` (default `India`; empty = all), `posted_from` (date, inclusive), `posted_to` (date, inclusive), `exclude_top` (0-50, default 0) | `Analytics` (fields below) | `422 posted_from is after posted_to`; `422` for invalid values |

## Functions and classes

### Constants
- `LEVELS = ["Junior", "Mid", "Senior", "Unclear"]`.
- `AGE_BUCKETS`: `0-7 days`, `8-30 days`, `31-90 days`, `91-180 days`, `181-365 days`, `Over a year`; plus `NOT_STATED = "Not stated"` for undated jobs.
- `TOP_COMPANIES = 25`: rows in the concentration table.
- `_DESC_YEARS`: in-memory cache `{job id: (content_hash, years found in description or None)}`. Lives for the life of the API process.

### Response models
- `Named {name, jobs}`, `CoverageRow {status, companies}`, `ConcentrationRow {company, jobs, cum_pct}`, `Breakdown {name, total, counts}`.
- `Analytics` fields:
  - `generated_at` (now, UTC), `data_as_of` (latest `companies.last_run_at`), `as_of_date` (today, server local date).
  - Echo of inputs: `country`, `posted_from`, `posted_to`, `exclude_top`, plus `excluded_companies` (the names actually left out).
  - Totals: `jobs`, `companies_with_jobs`, `jobs_dated`, `undated_excluded`.
  - `coverage`: every company grouped by its discovery `status` (largest group first; missing status shown as `UNKNOWN`). This covers all companies, not just those in scope.
  - `categories`: jobs per category, largest first, with the "Other / unclear from title" bucket always last.
  - `concentration`: top 25 companies by job count with cumulative percentage; `concentration_rest`: jobs outside the top 25.
  - `levels`: jobs per level (fixed order); `level_basis`: how many levels came from which evidence (e.g. title, experience field, description; names come from `classify.level`).
  - `level_by_category`: level counts per category.
  - `age`: jobs per age bucket (by `posted_date`), `by_month`: jobs per `YYYY-MM` of `posted_date`, `age_by_category`: age buckets per category.
  - `undated_by_company`: the 10 companies with the most jobs lacking a posted date.

### `_age_bucket(posted, today) -> str`
- Age in days (never negative) mapped to a bucket name; `Not stated` when there is no date.

### `_named(counter, order=None) -> list[Named]`
- Turns a counter into `Named` rows, either in a fixed order (zeros included) or most-common first (zeros dropped).

### `analytics(country, posted_from, posted_to, exclude_top, session) -> Analytics`
- **Steps:**
  1. Validate the date range.
  2. Load id, company, title, department, posted date and experience bounds of active jobs (optionally one country).
  3. Apply the date range in Python, counting undated jobs as excluded.
  4. Drop the `exclude_top` largest companies.
  5. Classify category and level; for `Unclear` levels, look up (or compute and cache) years from the description, 900 ids per query.
  6. Count everything and build the response.
- **Side effects:** read-only DB queries; updates the in-memory `_DESC_YEARS` cache.

## Data in and out

- **Reads:** `jobs` (`id`, `company_name`, `role_title`, `department`, `posted_date`, `experience_min_years`, `experience_max_years`, `is_active`, `country`, `content_hash`, `description_text`), `companies` (`name`, `status`, `last_run_at`).
- **Writes:** nothing in the DB.

## Gotchas and limits

- Everything is computed on each request; with many thousands of jobs the first call can be slow while descriptions are scanned (later calls reuse the cache).
- `country` is matched exactly (`India`, not `india`).
- `exclude_top` is applied after the date filter, so the "largest companies" are the largest within the chosen date range.
- The description cache is never pruned; entries for deleted jobs stay until the process restarts.
