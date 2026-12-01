# `backend/jobhunt/adapters/workday.py`

**Source:** [workday.py](../../../../../backend/jobhunt/adapters/workday.py)
**In one sentence:** Fetches job postings from companies whose careers site runs on Workday, filtering to the configured countries and fetching full job details only where they are still needed.

## What it does

Workday is an ATS (applicant tracking system: the software companies use to post jobs). Every Workday careers site exposes the same JSON API, called "CXS". This adapter asks that API for the list of open jobs, 20 at a time, then (for some jobs) asks for each job's detail record, which holds the full description, posting date and locations.

Two things make Workday harder than most platforms:

1. **Country filtering is site-specific.** The project only wants jobs in the countries listed in `config.yaml` under `scrape.countries` (for example `["India"]`). Workday lets a caller narrow the list with "facets" (filters such as country or location), but each company configures its facets differently, and some sites reject certain filters with HTTP 422 ("unprocessable request"). The adapter therefore builds a list of candidate filters, tries them best-first, and if all are rejected it fetches everything and filters by the location text itself.
2. **Detail requests are expensive and rate-limited.** One detail request per job adds up fast, and all Workday sites sit behind one shared Cloudflare front end (a network layer that blocks bursts of traffic) that answers too many requests with HTTP 429 ("too many requests"). So after a company's first successful run, the adapter fetches details only for jobs it does not already hold a description for **and** that were posted recently (the "incremental detail window", explained below).

If Workday starts answering 429 part-way through, the adapter keeps what it already has, marks the run as partial (so no stored jobs get closed by mistake), and stores the remaining jobs from their list entry alone.

## Where it fits

- Picked by [registry.py](registry.md) for companies whose `platform` is `"Workday"` and that have a `board_token`.
- Called by [scrape.py](../scrape.md) `run_company()`. `workday` is the only member of `scrape.INCREMENTAL_ADAPTERS`, so `run_company` fills two extra `CompanyRef` fields before calling it:
  - `last_success_at`: the `finished_at` time of this company's most recent `OK` row in `company_runs` (excluding the current run).
  - `known_ids`: every `jobs.job_id` for this company whose `description_text` is not null.
- Reads `scrape.countries` from `config.yaml` via [settings.py](../settings.md) `load_user_config()`.
- Uses `PoliteClient` from [crawl/polite.py](../crawl/polite.md) for every request (robots.txt, rate limiting, on-disk cache; detail requests pass `detail=True`, which keeps their cached copy longer).
- Uses shared types and parsers from [base.py](base.md): `CompanyRef`, `RawJob`, `Job`, `parse_location`, `parse_date`, `INDIAN_CITIES`, etc.
- Its `partial` flag tells [storage.py](../storage.md) `persist_company()` whether it may close jobs that were not seen. `RawJob.listing_only=True` tells storage to keep a stored job's existing fields and only mark it seen.
- `last_note` is saved by scrape into `companies.last_note` (shown in reports and the admin console).

## Functions and classes

### Constants
- `PAGE = 20`: jobs per list request (the most Workday accepts).
- `RECENT_DAYS = 7`, `CATCH_UP_DAYS = 30`: the two possible detail windows (see `detail_window`).
- `_POSTED_AGO`: regex for "N days ago" in the listing's `postedOn` text.
- `_REQ_ID`: regex for the requisition id at the end of a job URL (`..._R12345` or `..._R12345-1`).

### `_location_rx(countries) -> re.Pattern | None`
- **What it does:** Builds a case-insensitive whole-word regex matching any wanted country name. If India is wanted, it also matches every city in `INDIAN_CITIES` (Workday listings often name only the city).
- **Inputs:** list of country names. **Returns:** the regex, or `None` when no countries are configured.
- **Side effects:** none.

### `_listing_matches(p, rx) -> bool`
- **What it does:** Local (client-side) country filter used only when no server filter worked. Keeps a listing if its `locationsText` or `externalPath` (hyphens turned into spaces) names a wanted place, or if `locationsText` is a count like "3 Locations" (the real places are unknown, so it is kept rather than wrongly dropped).
- **Returns:** `True` to keep. Always `True` when `rx` is `None`.

### `_req_id(p) -> str | None`
- **What it does:** Works out the requisition id (the company's own job number, the same value as the detail's `jobPostingInfo.jobReqId`) from a list entry alone, so the adapter can compare it with `known_ids` without a detail request.
- **How:** Usually `bulletFields[0]` holds it; a bullet field is accepted only if the URL tail ends with `_<that value>` (optionally `-<n>`). Otherwise the text after the last `_` in the URL tail is used, minus a trailing `-<digit>`. Last resort: the first bullet field, or the whole path.
- **Notes:** Getting this right matters: if it differs from the `jobReqId` stored earlier, the job looks "unknown" and its detail is fetched again.

### `_posted_age_days(p) -> int | None`
- **What it does:** Turns the listing's `postedOn` text into an age in days: "Posted Today" = 0, "Posted Yesterday" = 1, "Posted 3 Days Ago" = 3, "Posted 30+ Days Ago" = 31 (the `+` adds one so it falls outside a 30-day window).
- **Returns:** `None` if the text has none of these shapes.

### `detail_window(last_success_at, now) -> int | None`
- **What it does:** Decides how many days back to fetch details for.
- **Returns:**
  - `None` if the company has never had a successful run: fetch details for every job (subject to `known_ids`, see Gotchas).
  - `7` if the last successful run finished within the last 7 days.
  - `30` otherwise (a catch-up after a gap).
- **Side effects:** none. Public so it can be tested.

### `_facet_candidates(facets, countries) -> list[tuple[dict, str]]`
- **What it does:** Calls `_facet_filter` repeatedly, each time telling it to skip the variants already returned, and collects every distinct filter variant in best-first order, each with a human-readable note.
- **Returns:** a list of `(appliedFacets, note)`; empty when no usable facet exists or no countries are configured.

### `_facet_filter(facets, countries, skip=None) -> tuple[dict, str]`
- **What it does:** Looks at the facets the first (unfiltered) list response offers and builds one `appliedFacets` value. Facet values can be nested; they are flattened first. Order of preference:
  1. **Country facet:** any facet whose parameter name contains "country" and whose value's `descriptor` equals a wanted country (case-insensitive). All matching ids are grouped by parameter.
  2. **All location facets together:** facets whose parameter name contains "location" and whose value names a wanted country, or (for India) an Indian city.
  3. **One location facet parameter at a time:** if the combined location filter was already tried (rejected), each location parameter is offered alone, because some boards reject one parameter but accept another.
- **Returns:** `(appliedFacets, note)`, or `({}, reason)` when nothing (new) is usable.

### `class WorkdayAdapter`
`name = "workday"`. Attributes set during a run: `last_note` (summary text), `partial` (bool).

#### `can_handle(company) -> bool`
`True` when `company.platform == "Workday"` and `board_token` is set.

#### `async fetch_jobs(company, client) -> list[RawJob]`
Step by step:

1. **Parse the token.** `board_token` is `"{host}|{tenant}|{site}"`; the API base is `https://{host}/wday/cxs/{tenant}/{site}`.
2. **Unfiltered first page.** `POST {base}/jobs` with `{"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}`. Any non-200 here raises `AdapterError` (the company fails).
3. **Try filters.** For each candidate from `_facet_candidates`, request page 0 again with that filter:
   - 200: use it, stop trying.
   - 429: raise `AdapterError` (Workday is throttling; the whole company is retried another time).
   - anything else (typically 422): note "filter rejected" and try the next candidate.
4. **Fallback.** If no filter was accepted, page through all jobs unfiltered and keep only listings that pass `_listing_matches` (location text check). If no countries are configured, nothing is filtered.
5. **Page through the list.** Requests offset 20, 40, ... until `total` is reached or a page comes back empty. If a page returns non-200 (for example 429), paging stops, the note records where, and `partial = True`. `partial` is also set if fewer postings than `total` were collected.
6. **Decide which jobs get a detail request** (the incremental detail window):
   - If the job's `_req_id` is in `company.known_ids` (a description is already stored): skip, counted as "already stored".
   - Else if a window applies (`detail_window` is 7 or 30) and the listing's age (`_posted_age_days`) is known and greater than the window: skip, counted as "older than N days".
   - Otherwise fetch `GET {base}{externalPath}` (with `detail=True`). A 429 sets a stop flag: no further detail requests are made in this run, but the loop continues so every remaining job is still returned from its listing.
   - Jobs whose age cannot be parsed are fetched (not skipped).
7. **Build `RawJob`s.** `source_id` = detail `jobReqId`, else `_req_id`. `source_url` = detail `externalUrl`, else `https://{host}/{site}{externalPath}`. `listing_only=True` whenever no detail was obtained.
8. **Write `last_note`**, e.g. `"country facet ['locationCountry']; details only for new jobs posted in the last 7 days; 412 jobs listed, 412 fetched, 412 kept; details skipped: 400 already stored, 3 older than 7 days"`, plus a count of jobs left without details and why.

- **Returns:** one `RawJob` per kept posting (no cap).
- **Side effects:** network requests; sets `self.partial` and `self.last_note`.

#### `normalize(raw, company) -> Job`
Maps one posting to the shared `Job` shape (see Data in and out).

## Data in and out

**Endpoints**
- List: `POST https://{host}/wday/cxs/{tenant}/{site}/jobs`, JSON body `{appliedFacets, limit: 20, offset, searchText: ""}`. Response: `total`, `jobPostings[]`, `facets[]`.
- Detail: `GET https://{host}/wday/cxs/{tenant}/{site}{externalPath}`. Response: `jobPostingInfo`.

**Field mapping** (detail `jobPostingInfo` = `info`, listing = `p`)

| Job field | Source |
|---|---|
| `job_id` | `info.jobReqId`, else `_req_id(p)` |
| `role_title` | `info.title`, else `p.title` |
| `posted_date` | `info.startDate` (the date the posting went live). The listing's "Posted N Days Ago" is **not** turned into a date. |
| `posted_date_raw` | `info.startDate`, else `p.postedOn` (e.g. "Posted 30+ Days Ago") |
| `closing_date` / `_raw` | `info.endDate` |
| `location_raw` | `info.location` and `info.additionalLocations` joined with "; ", else `p.locationsText` |
| `city`, `state`, `country` | `parse_location(location_raw)`; country falls back to `info.jobRequisitionLocation.country.descriptor` |
| `workplace_type` | `info.remoteType` normalised (remote / hybrid / onsite), else words in the location text |
| `employment_type` | `info.timeType`, else `p.timeType`, normalised (e.g. "Full time" -> "Full-time") |
| `description_html` / `_text` | `info.jobDescription` |
| `apply_url` | `info.externalUrl`, else `source_url` |
| `source_platform` | `"Workday"` |

Left null: `department`, `team`, salary fields. Experience is not mapped here; the shared `finalize_job` in [base.py](base.md) may extract it from the title or description text.

For a listing-only job (no detail), only `job_id`, title, `posted_date_raw` (the "Posted ..." text), `location_raw`, `employment_type` and URLs are filled. For a job already in the database, storage ignores these and keeps the stored copy; for a brand-new job outside the window, this thinner record is what gets stored.

## Gotchas and limits

- **No caps** on postings or detail requests; paging ends only when `total` is reached or a page is empty.
- **The detail window only applies after a successful run.** Before the first `OK` run, `detail_window` returns `None` and the note says "first run: details for all jobs". However, the `known_ids` skip is applied regardless, so if descriptions are already stored (for example from an earlier failed or partial run), those jobs are skipped even on a "first run".
- **Known jobs are never re-fetched.** Once a description is stored, later edits to it on Workday are not picked up by this adapter (by design, to save requests).
- **New but old jobs get thin records.** A job first seen when it is already older than the window (for example "Posted 30+ Days Ago" after a 7-day gap) is stored without description or posted date.
- **429 behaviour differs by stage:** during filter selection it fails the company; during paging it marks the run partial and keeps what was collected; during details it stops further detail requests but keeps every listing.
- **422 on a filter** is expected on some boards; the next variant is tried, ending with the unfiltered local match.
- The local fallback keeps "N Locations" listings it cannot place, so a few out-of-country jobs can slip through in that mode.
- The docstring mentions the behaviour matches "the old career_job_monitor" (a predecessor project); there is no code dependency on it.
