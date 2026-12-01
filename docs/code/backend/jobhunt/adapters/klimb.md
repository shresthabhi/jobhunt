# `backend/jobhunt/adapters/klimb.py`

**Source:** [klimb.py](../../../../../backend/jobhunt/adapters/klimb.py)
**In one sentence:** Reads a company's Klimb career site through Klimb's public JSON endpoints, following "load more" pages until the list ends.

## What it does

Klimb is an Indian recruiting platform (an ATS, applicant tracking system) whose career sites live at `jobs.klimb.io/{slug}`, often embedded in a company's own careers page. Two public JSON endpoints serve the jobs: the first returns the company and the first batch of positions plus a `loadMore` flag; further batches are fetched by passing the id of the last position seen (`lastPosId`). The adapter repeats this until there are no more pages or a page adds nothing new.

Klimb gives structured experience and salary ranges, which are used as stated. It publishes no posting date and no salary currency, so those stay empty.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Klimb"` and a slug is available (from `board_token`, or parsed from `api_endpoint`); e.g. FlexiLoans and IndiaMART via [overrides.yaml](overrides.md).
- Called by [scrape.py](../scrape.md); output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### Constants
- `BASE = "https://jobs.klimb.io"`; `MAX_PAGES = 50` (guard on "load more" pages); `_SLUG` (regex to take the slug from a `klimb.io/...` URL); `_PERIOD` (maps `p.a`, `pa`, `per annum` → `year`; `p.m`, `pm` → `month`).

### `klimb_slug(company) -> str | None`
- Returns `board_token` if set, else the slug found in `api_endpoint`, else `None`.

### `_num(v) -> float | None`
- Converts a value to a float; empty or non-numeric gives `None`.

### `_etype(v) -> str | None`
- Klimb's `positionType` mixes employment types ("Permanent") with role kinds ("Individual Contributor"). This normalises the value and keeps it only if it is one of Full-time, Part-time, Contract, Internship, Temporary.

### `KlimbAdapter`
- `name = "klimb"`.
- **`can_handle(company)`:** platform `"Klimb"` and `klimb_slug(company)` is not `None`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - GET the first page; non-200 raises `AdapterError`.
  - While `more` is true, GET the next page using the last position id; non-200 raises `AdapterError(... "(partial list)")`. New positions (ids not already seen) are appended; `more` = `showLoadMore` and at least one new position.
  - If the loop runs all 50 times, raises `AdapterError("more than 50 pages ...; stopped (partial)")`.
  - Returns one `RawJob` per position with an id; `source_url` = `https://jobs.klimb.io/{slug}/{id}`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Endpoints:**
  - First page: `GET https://jobs.klimb.io/ChatBot/getCustomerId/{slug}` → `{company, positions, loadMore}`.
  - Next pages: `GET https://jobs.klimb.io/{slug}?lastPosId={id}` → `{jobs: {positions}, showLoadMore}`.
- **Field mapping:**
  - `job_id` ← `id`; `role_title` ← `title`; `department` ← `department`.
  - Location ← `location.searchText`, else `location.gPlace.formatted_address`, parsed.
  - `employment_type` ← `positionType` filtered by `_etype`.
  - Experience ← `expRange.minimum` / `maximum`; `experience_raw` like `"2-5 years"` (with `?` for a missing side).
  - Salary ← `salary.minimum` / `maximum`; `salary_raw` like `"600000 - 900000 P.A"` (numbers plus `salType`); period from `salType` via `_PERIOD`.
  - `description_html` ← `description`; text derived.
  - `source_url` ← `https://jobs.klimb.io/{slug}/{id}`; `apply_url` ← that URL + `/apply`; `source_platform` = `"Klimb"`.
- **Left null:** `posted_date` (not published), closing date, `salary_currency` (not given), team.

## Gotchas and limits

- The 50-page guard fails the whole company rather than saving a partial list.
- Off-by-one edge in the guard: if the list genuinely ends on the 50th "load more" page, the loop finishes without hitting its `break`, so the `else` branch still raises the "more than 50 pages" error even though the list was complete.
