# `backend/jobhunt/api/query.py`

**Source:** [query.py](../../../../../backend/jobhunt/api/query.py)
**In one sentence:** Turns the job search box and filter parameters into one database query, shared by `GET /jobs` and `GET /export`.

## What it does

The frontend's job list has a search box and many filters (country, city, remote/hybrid/onsite, posted date, experience, salary...). This module converts those inputs into a SQLAlchemy `SELECT` over the `jobs` table, adds relevance ranking for text searches, and provides sorting, counting and search-result snippets.

**Text search** uses SQLite FTS5 (Full-Text Search: a special index, the `jobs_fts` table, that finds words quickly and scores matches) when that table exists. The user's text is parsed into a safe FTS5 expression: every term is quoted, so punctuation or operators typed by the user cannot break the query. Results are ranked with BM25 (a standard relevance formula), weighting a hit in the title 10x, company 4x, department 2x, location and description 1x. If FTS5 is not available (non-SQLite database, or the index is missing), a slower `LIKE` (substring) search over the same five fields is used instead.

**Null handling** is strict and documented in the module: a filter on a field never matches jobs where that field is unknown (NULL), with one exception: the `experience` filter keeps jobs that state no experience requirement, because "not stated" is not the same as "doesn't fit". Nothing is guessed to make a job match. (Title-exclusion filters also keep jobs with no title.)

## Where it fits

- Used by [jobs.py](jobs.md) (`GET /jobs`, `GET /export`).
- Reads the `jobs` table, the `jobs_fts` virtual table (created by a migration), and `new_job_events` (for `run_id`).
- `profile=true` reads the `filters` section of `config.yaml` via `load_user_config` ([settings.py](../settings.md)).

## Functions and classes

### `SortKey`, `HIT_START`/`HIT_END`, `FTS_WEIGHTS`
- `SortKey`: allowed `sort` values: `relevance`, `posted`, `first_seen`, `company`, `title`, `closing`.
- `HIT_START = "⟦"`, `HIT_END = "⟧"`: markers around matched words in snippets (plain text, not HTML, so nothing can be injected).
- `FTS_WEIGHTS = "10.0, 4.0, 2.0, 1.0, 1.0"`: BM25 weights for title, company, department, location, description.

### `class JobFilters(BaseModel)` and `job_filters(...) -> JobFilters`
`job_filters` is the FastAPI dependency that reads query-string parameters; it just packs them into a `JobFilters`. List parameters are repeatable (`?country=India&country=unknown`).

| Parameter | Meaning |
|---|---|
| `q` | Search text (see `parse_search`). |
| `company` | Exact company names. |
| `company_id` | Company ids. |
| `platform` | `source_platform` values (ATS name). |
| `country` | Country names; the special value `unknown` matches jobs with no country. |
| `city` | Matches the parsed `city` (case-insensitive exact) **or** a substring of the raw location text. |
| `workplace` | `remote` / `hybrid` / `onsite` (lower-cased before matching). |
| `employment_type` | Exact values. |
| `include_closed` | Default false: only active jobs. |
| `posted_within_days` | `posted_date >= today - N days` (N >= 0). |
| `posted_after` | `posted_date >= date`. |
| `seen_after` | `first_seen_at >` the given time ("new since last visit"). Timezone is dropped, so pass UTC. |
| `run_id` | Jobs first seen in that scrape run (via `new_job_events`). |
| `experience` | "My years of experience" (>= 0): keeps jobs whose stated range contains it, jobs with only one bound that fits, and jobs with no stated range. |
| `has_salary` | `true`: `salary_raw` present; `false`: absent. |
| `exclude` | Words that must not appear in the title (substring, case-insensitive). |
| `profile` | Also apply the `filters` from `config.yaml` (see `_profile_clauses`). |
| `sort`, `order` | Sort key and `asc`/`desc` (default `desc`). |

### `parse_search(q) -> tuple[str | None, list[str]]`
- **What it does:** turns user search text into an FTS5 match expression for required terms, plus a list of excluded terms.
- **Syntax:**
  - `python backend`: both words, each as a prefix match (`"python"* "backend"*`).
  - `"data engineer"`: exact phrase (no prefix star).
  - `-sales`: exclude this term.
  - `java OR kotlin`: either. Leading, trailing or repeated `OR`s are dropped.
- **Notes:** characters other than letters, digits, spaces and `+ # . -` are replaced by spaces. A term ending in a non-alphanumeric character (e.g. `c++`, `c#`) gets no prefix star. Returns `(None, [...])` when no required term remains.

### `_fts_available(session) -> bool`
- True only on SQLite when a table named `jobs_fts` exists. Checked on each call.

### `_fts_ids(expr)`
- A sub-select of `jobs_fts.rowid` (= `jobs.id`) matching an FTS expression.

### `_like_any(term)`
- `ILIKE %term%` on title, company, department, raw location or description.

### `_profile_clauses(fts) -> list`
- **What it does:** converts `config.yaml` `filters` into SQL conditions:
  - `target_keywords`: title must contain at least one (FTS search restricted to the `role_title` column, or `ILIKE`).
  - `exclude_keywords`: title must not contain any (titles that are NULL are kept).
  - `locations`: city equals one, or raw location contains one; the word `remote` (or `remote_ok: true`) adds "workplace is remote" as an alternative.
  - `min_experience_years` / `max_experience_years`: keep jobs whose stated range overlaps; unstated experience is kept.

### `build_job_query(session, f) -> tuple[Select, rank | None, str | None]`
- **What it does:** builds `SELECT jobs ... WHERE <all filters>`.
- **Text search with FTS:** joins a ranked sub-query of `jobs_fts` (`rowid`, `bm25(...)`) and returns that rank column for sorting; excluded terms become `id NOT IN (fts match)`. If the text has no searchable terms at all, the query is forced to match nothing.
- **Text search without FTS:** each word or quoted phrase becomes a `_like_any` condition (all must match); `-word` becomes `NOT _like_any`.
- **Returns:** the statement, the rank column (or `None`), and the FTS expression (used for snippets).
- **Side effects:** read-only (checks for `jobs_fts`, may read `config.yaml`).

### `apply_sort(stmt, f, rank) -> Select`
- **Default:** `relevance` when a ranked text search was done, else `posted`.
- `relevance` sorts by BM25 ascending (lower is better), then id descending.
- Other keys sort by their column; NULL values always go last whichever direction; ties broken by id descending.

### `count(session, stmt) -> int`
- `SELECT count(*)` over the statement with ordering removed.

### `snippets(session, ids, match_expr) -> dict[int, str]`
- **What it does:** for the given job ids, an excerpt of the description (FTS column 4) of about 24 tokens around the match, with hits wrapped in `⟦ ⟧` and gaps marked `…`. Only returned when a hit marker is actually present.
- **Notes:** ids are cast to `int` before being inserted into the SQL text, so they cannot inject SQL.

## Data in and out

- **Reads:** `jobs` (role_title, company_name, department, location_raw, description_text, is_active, company_id, source_platform, country, city, workplace_type, employment_type, posted_date, first_seen_at, experience_min_years, experience_max_years, salary_raw, closing_date), `jobs_fts`, `new_job_events.job_pk`/`run_id`, `config.yaml` `filters`.
- **Writes:** nothing.

## Gotchas and limits

- The `LIKE` fallback is simpler than FTS: `OR` is ignored (so `java OR kotlin` requires both words), and `-"a phrase"` is not recognised as an excluded phrase (the quotes stay in the search term).
- `posted_within_days` uses the server's local date (`date.today()`).
- Filters on `country`, `city`, `workplace`, etc. never match jobs where that field is NULL, except `country=unknown`.
