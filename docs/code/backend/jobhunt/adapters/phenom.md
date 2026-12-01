# `backend/jobhunt/adapters/phenom.py`

**Source:** [phenom.py](../../../../../backend/jobhunt/adapters/phenom.py)
**In one sentence:** Reads jobs from Phenom People career sites by extracting the JSON data that each server-rendered page embeds as `phApp.ddo`.

## What it does

Phenom is a career-site platform that runs on the company's own domain (for example `careers.abb`). Its pages are rendered on the server and carry a JavaScript object `phApp.ddo = {...}` containing the page's data in JSON form. This adapter reads that object instead of calling Phenom's `POST /widgets` API (not used). The pages it fetches are allowed by the sites' robots.txt.

It first loads the company's careers URL to find the site "base" (for example `https://careers.abb/global/en/`). It then pages through `search-results`, 10 jobs per page, always sorted by "Most recent" because the default relevance order shifts between requests and loses jobs. For each job it fetches the job page for the full description.

Country filtering uses the search page's `country` aggregation (the list of filter values and counts the site shows). Matching values (full names such as "India", or ISO-3 codes such as "IND" on some tenants) are passed as `qcountry`. Some Phenom sites are shared by a group of companies; when the site has a `company` facet that equals this company's name, only that company's jobs are kept.

## Where it fits

- Picked by [registry.py](registry.md) when `platform == "Phenom"` and `careers_url` is set.
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md).
- Uses `job_posting` from [schema_org.py](schema_org.md) for a JSON-LD fallback, shared parsers from [base.py](base.md), `PoliteClient` from [crawl/polite.py](../crawl/polite.md), `scrape.countries` from [settings.py](../settings.md).

## Functions and classes

### Constants
- `MAX_PAGES = 400`: per country value, stop after 400 list pages (10 jobs each).
- `_COUNTRY_CODES`: code spellings accepted for a configured country (India: IND/IN, United States: USA/US, ...).
- `_ISO3_NAMES`: 3-letter code -> country name, for the `country` field of a job.
- `_SKIP_VALUES`: placeholder values treated as empty ("unspecified", "other", "n/a", ...).

### `_ddo(html) -> dict | None`
Finds `phApp.ddo = ` in the page and decodes the JSON object right after it.

### `_site_base(html, final_url) -> str | None`
The first `"baseUrl"` in the page on the same host; otherwise the `/{country}/{lang}/` prefix of the URL path (e.g. `/global/en/`). Always ends with `/`.

### `_aggs(search) -> dict`
Turns `data.aggregations` into `{field: {value: count}}`.

### `_country_values(facet, countries) -> list[str]`
Facet values equal (case-insensitive) to a configured country name or one of its codes ("united states of america" also counts for United States).

### `_canonical(html)`
The page's `<link rel="canonical">` URL.

### `_val(v)`
Cleaned value, or `None` for placeholders.

### `_city(v)`
`None` when the city field says "Remote", "Multiple" or "Various".

### `class PhenomAdapter`
`name = "phenom"`; sets `last_note`.

#### `can_handle(company)`
`platform == "Phenom"` and `careers_url` set.

#### `_get(client, url)`
HTML GET that turns robots refusals and non-200 responses into `AdapterError`.

#### `async fetch_jobs(company, client) -> list[RawJob]`
1. GET `careers_url` (redirects followed). Find the base with `_site_base`, from the page or (if the page is a stale 404 shell) from the careers URL path. No base -> `AdapterError`.
2. Inner `search(qcountry, start)`: `GET {base}search-results?sortBy=Most%20recent[&qcountry=..][&from=N]`; requires `ddo.eagerLoadRefineSearch` with status 200/absent, else `AdapterError`. Only `from=N` is used, never `from=N&s=1`, because the latter drops the country filter.
3. Decide filter values:
   - countries configured and the site has a `country` facet: matching values; if none match, the note says so and **0 jobs** are fetched;
   - countries configured, no facet: fetch everything (noted);
   - no countries: fetch everything.
4. For each value, page until `totalHits` is reached, a page is empty, or `MAX_PAGES`. Jobs are keyed by `jobSeqNo` (else `jobId`). The note records total listed, the facet's own count if different, and how many unique jobs were collected.
5. **Group sites:** if the `company` facet has more than one value and one equals the company name (case-insensitive), keep only jobs with that `company`.
6. For each job (unique by `jobId`), GET `{base}job/{jobId}` (`detail=True`). Read `ddo.jobDetail.data.job`, the canonical URL (used as `source_url` if on the same host), and the JSON-LD JobPosting. `RawJob.detail = {"job": ..., "jsonld": ...}` or `None` if neither was found. Robots refusals on job pages are tolerated (job kept without detail).

#### `normalize(raw, company) -> Job`
Each field: detail job first, then the list entry (`get()` helper). See mapping.

## Data in and out

**Requests (GET HTML)**: `careers_url`; `{base}search-results?sortBy=Most%20recent&qcountry={value}&from={N}`; `{base}job/{jobId}`.

| Job field | Source |
|---|---|
| `job_id` | `jobId` (else `jobSeqNo`) |
| `role_title` | `title` |
| `department` | `category` |
| `posted_date` / `_raw` | `postedDate` (ISO timestamp). JSON-LD `datePosted` is deliberately not used (it looks like an SEO refresh date). |
| `closing_date` / `_raw` | detail `expiryDate` |
| `location_raw` | `multi_location[]` joined with "; ", else `location` |
| `city` | `city` (unless "Remote"/"Multiple"/"Various"), else parsed from `location` |
| `state` | `state`, else parsed |
| `country` | `country` (ISO-3 codes and short names expanded), else parsed |
| `workplace_type` | `RemoteType`/`remoteType` text; else `remoteValue == "yes"` -> remote; else from the location text |
| `employment_type` | `type`, else `jobType` |
| experience | `experience`: if it contains HTML it is converted to text first; parsed as a range; raw text kept only when 60 characters or fewer |
| `description_html` | detail `description`, else JSON-LD `description` (unescaped) |
| `apply_url` | `applyUrl`, else `source_url` |

Left null: `team`, salary (fields such as Cisco's `compensationRange` or Quest Global's `Salary_Grid_*` are internal and not shown on the job page, so they are ignored).

## Gotchas and limits

- `MAX_PAGES = 400` (about 4,000 jobs per country value) is a hard stop; see report.
- A site with a `country` facet that lacks the configured country returns 0 jobs by design.
- `qcountry` must not be combined with `s=1`, or the filter is silently dropped.
