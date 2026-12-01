# `backend/jobhunt/discovery/jobjson.py`

**Source:** [jobjson.py](../../../../../backend/jobhunt/discovery/jobjson.py)
**In one sentence:** A heuristic that looks inside any JSON response and decides whether (and where) it contains a list of job postings.

## What it does

Many careers sites load their jobs from a private JSON API in the background. When discovery watches a page's network traffic it sees dozens of JSON responses: menus, translations, blog posts, filters, and, somewhere, the job list. This module tells them apart without knowing the site.

It walks the JSON tree (up to 7 levels deep) looking for lists of objects. A list counts as "job-like" when at least half of its first 20 items look like a job. An item looks like a job when it has a **title-like key** (`title`, `jobTitle`, `designation`, `position`, `name`, ...) **and** at least one **job-specific key** (`location`, `department`, `jobId`, `applyUrl`, `postedDate`, `experience`, `employmentType`, ...). Generic keys like `id`, `url`, `slug` or `date` do not count, because blog posts and CMS blocks have those too. If the only title-like key is a generic `name` or `text`, two job-specific keys are required (to reject things like "employee stories" with name + location).

If the endpoint URL itself says jobs (`/jobs`, `/openings`, `/positions`, `/requisitions`, ...), the test is relaxed: a specific title key alone is enough. A list that passes the strict test always beats one that passes only the relaxed test; among equals, the longer list wins.

## Where it fits

- Used by [discovery/browser.py](browser.md) on every captured JSON response (`find_job_list`, `total_hint`, `NON_JOB_URL`).
- Used by [discovery/probes.py](probes.md) to test an API endpoint from the input CSV.
- `_looks_like_job` is used by [discover.py](../discover.md) to pick the best captured JSON response.

## Functions and classes

### `TITLE_KEYS`, `STRONG_JOB_KEYS`
- Key-name sets (lower-case, `-` normalised to `_`). See the source for the full lists.

### `NON_JOB_URL`
- Regex of URL words that mark a response as not a job list (`master`, `config`, `filter`, `facet`, `lookup`, `blog`, `news`, `cms`, `translation`, `menu`, `_next/data`, `page-data`, ...). Applied by browser.py to the URL path before parsing.

### `_norm(k) -> str`
- Lower-case and replace `-` with `_`.

### `JOB_URL_PATH`
- Regex for URL paths that name jobs: `job`/`jobs` as a word or prefix, `jobpost`, `opening(s)`, `vacanc`, `position(s)`, `requisition(s)`, `posting(s)`, `reqlist`.

### `_looks_like_job(d, url_says_jobs=False) -> bool`
- The per-item test described above.

### `find_job_list(data, depth=0, path="$", url=None) -> tuple[str, list[dict]] | None`
- **What it does:** returns `(json_path, items)` for the best job-like list, or `None`. `json_path` uses `$` for the root, `.key` for object keys and `[0]` for the first element of a list (e.g. `$.data.jobs`).
- **Inputs:** `data` (parsed JSON), `url` (the endpoint, used only to decide whether to relax the test).
- **Side effects:** none.

### `_scan(data, depth, path, relaxed_ok) -> tuple[int, str, list] | None`
- Recursive helper. Scores a list 2 (strict match) or 1 (relaxed match), then searches every child of a dict and the first element of a list, keeping the best `(score, length)`.

### `total_hint(data) -> int | None`
- **What it does:** finds a "total jobs" number the API reports, which may be larger than the page of items returned. Looks for integer keys `total`, `totalCount`, `total_count`, `totalFound`, `totalResults`, `count`, `totalHits`, `totalJobs`, `hits` at the top level, then inside `data`, `meta`, `result`, `results`, `pagination`, `paging`, `searchResults` (recursively).

## Data in and out

- None: pure functions over parsed JSON.

## Gotchas and limits

- Only the first element of a nested list is explored, so a job list nested inside the second item of an outer list is not found.
- Only the first 20 items of a list are sampled.
- Key names are matched exactly after normalisation; camelCase like `jobTitle` works because it is lower-cased to `jobtitle`.
