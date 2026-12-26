# `backend/jobhunt/adapters/workday.py`

**Source:** [workday.py](../../../../../backend/jobhunt/adapters/workday.py)
**In one sentence:** Fetches job postings from companies whose careers site runs on Workday, filtering to the configured countries and fetching full job details only where they are still needed.

## What it does

Workday is an ATS (applicant tracking system: the software companies use to post jobs). Every Workday careers site exposes the same JSON API, called "CXS". This adapter asks that API for the list of open jobs, 20 at a time, then (for some jobs) asks for each job's detail record, which holds the full description, posting date and locations.

Two things make Workday harder than most platforms:

1. **Country filtering is site-specific.** The project only wants jobs in the countries listed in `config.yaml` under `scrape.countries` (for example `["India"]`). Workday lets a caller narrow the list with "facets" (filters such as country or location), but each company configures its facets differently, and some sites reject certain filters with HTTP 422 ("unprocessable request"). The adapter therefore builds a list of candidate filters, tries them best-first, and if all are rejected it fetches everything and filters by the location text itself.
2. **Detail requests are expensive and rate-limited.** Workday throttles many requests with HTTP 429. So the adapter opens the pages of recent jobs only, newest first, and never those whose description is stored. How far back it goes depends on the company's last successful run; see [How old a job may be](#how-old-a-job-may-be-and-still-get-its-description).

### How old a job may be and still get its description

`scrape.workday_detail_days` is `null` in `config.yaml` since 2026-12-26 (it was `7`):

| The company's last successful scrape | Job pages opened |
|---|---|
| 7 days ago or less (a normal day) | jobs posted in the last 7 days |
| more than 7 days ago | jobs posted in the last 30 days, for this one run |
| never (a new company) | every job |

Jobs of unknown age are always included, and each run also opens `scrape.workday_catch_up_per_run` (10) older jobs.

**Why not a fixed 7 days.** A job that is first seen when it is already more than 7 days old was left to the slow catch-up. That happens after every long gap: Genpact's scrapes timed out from 11 to 17 December 2026, the next one that worked was on the 24th, and 294 of its 937 new jobs got no text. There were 17 such gaps at Workday companies in the month before.

**Why not a fixed 30 days.** Of the 4,219 open jobs without text at the companies with gaps (Workday and Jio), 939 were posted in the last 30 days, and most come from when scraping began or from a gap. Daily runs cover new jobs with 7 days, and opening more pages makes Workday refuse us.

**Newest first.** Pages are opened from the newest job to the oldest: first the jobs within the window, then unknown ages, then the older catch-up jobs. When Workday stops us part-way, the jobs left without text are the oldest.

**Limits.** The wider window lasts one successful run. If Workday stops us during that run, the rest is left to the 10 a run. A company's first scrape opens every page, so it takes longer and is more likely to be refused.

The country filter that worked is remembered per board for 7 days (`data/scrape/workday_filters.json`), so a run starts with one request instead of two. If the board rejects it or returns nothing, the facets are read again.

The adapter scans all listing pages and reconciles unique requisitions against the reported total. A failed listing page marks the snapshot partial and stops further requests for that company. The scheduler can retry after the host cooldown and reuse cached pages. A retry that mixes cached and fresh pages checks the first page again before allowing closures. If details are throttled after the listing scan, the adapter saves the complete list with whatever details it already fetched.

## Where it fits

- Picked by [registry.py](registry.md) for companies whose `platform` is `"Workday"` and that have a `board_token`.
- Called by [scrape.py](../scrape.md) `run_company()`. `workday` is the only member of `scrape.INCREMENTAL_ADAPTERS`, so `run_company` fills two extra `CompanyRef` fields before calling it:
  - `last_success_at`: the `finished_at` time of this company's most recent `OK` row in `company_runs` (excluding the current run).
  - `known_ids`: every `jobs.job_id` for this company whose `description_text` is not null.
- Reads `scrape.countries` and `scrape.workday_detail_days` from `config.yaml` via [settings.py](../settings.md) `load_user_config()`.
- Uses `PoliteClient` from [crawl/polite.py](../crawl/polite.md) for every request (robots.txt, rate limiting, on-disk cache; detail requests pass `detail=True`, which keeps their cached copy longer).
- Uses shared types and parsers from [base.py](base.md): `CompanyRef`, `RawJob`, `Job`, `parse_location`, `parse_date`, `INDIAN_CITIES`, etc.
- Its `partial` flag tells [storage.py](../storage.md) `persist_company()` whether it may close jobs that were not seen. `RawJob.listing_only=True` tells storage to preserve existing details and fill in the posting date if it is missing.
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
- **What it does:** Decides how many days back to fetch details for if `scrape.workday_detail_days` is null or omitted.
- **Returns:**
  - `None` if the company has never had a successful run: fetch details for every job (subject to `known_ids`, see Gotchas).
  - `7` if the last successful run finished within the last 7 days.
  - `30` otherwise (a catch-up after a gap).
- **Side effects:** none. Public so it can be tested.

### `_posted(p, observed, today) -> (date | None, int | None)`
- **What it does:** The posting date and the age in days today of a listing read on `observed`. "30+ Days Ago" gives an age (31) but no date.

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
   - 400 or 422: note "filter rejected" and try the next candidate.
   - Other errors fail the company and leave its existing jobs available.
4. **Fallback.** If no filter was accepted, page through all jobs unfiltered and keep only listings that pass `_listing_matches` (location text check). If no countries are configured, nothing is filtered.
5. **Page through the list.** Request offsets 20, 40, and so on using the first page's total. Workday results can mix newer and older listings on the same page. A failed page stops paging and detail fetches. A count mismatch or a changed first page during a resumed listing keeps the result partial.
6. **Decide which jobs get a detail request.** Use `scrape.workday_detail_days` when it is configured. Otherwise (`null`, the repo's setting) use `detail_window`. Jobs are handled newest first.
   - If the job's `_req_id` is in `company.known_ids` (a description is already stored): skip, counted as "already stored".
   - If the listing's age is known and exceeds the detail window, count it as "older than N days". The newest `scrape.workday_catch_up_per_run` (10) such jobs per run are fetched anyway, so older jobs get their text over time.
   - Fetch details for the other listings using `GET {base}{externalPath}` with `detail=True`. On 401, 403, 429 or 503, keep the remaining listings and stop requesting details.
7. **Build `RawJob`s.** `source_id` = detail `jobReqId`, else `_req_id`. `source_url` = detail `externalUrl`, else `https://{host}/{site}{externalPath}`. `listing_only=True` whenever no detail was obtained.
8. **Write `last_note`**, e.g. `"country facet ['locationCountry']; details only for new jobs posted in the last 7 days; 412 jobs listed, 412 fetched, 412 kept; details skipped: 400 already stored, 3 older than 7 days"`, plus a count of jobs left without details and why.

- **Returns:** one `RawJob` per kept posting (no cap), newest first.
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
| `posted_date` | `info.startDate`, or a date derived from the listing's exact age and the original HTTP response date |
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

Listing-only jobs can appear in `GET /jobs?platform=Workday&posted_within_days=7` when the listing provides an exact age. Labels such as "Posted 30+ Days Ago" leave the date unknown unless details provide it.

## Gotchas and limits

- Known job descriptions are reused across runs. A listing can supply a missing posted date during a later run.
- Older open jobs can be stored with just listing fields. The API's posting-date filter controls which of those jobs appear in a results view.
- **422 on a filter** is expected on some boards; the next variant is tried, ending with the unfiltered local match.
- The local fallback keeps "N Locations" listings it cannot place, so a few out-of-country jobs can slip through in that mode.
- The docstring mentions the behaviour matches "the old career_job_monitor" (a predecessor project); there is no code dependency on it.
