# `backend/jobhunt/adapters/successfactors.py`

**Source:** [successfactors.py](../../../../../backend/jobhunt/adapters/successfactors.py)
**In one sentence:** Reads jobs from SAP SuccessFactors "Recruiting Marketing" career sites by parsing their server-rendered HTML search pages and job pages.

## What it does

SAP SuccessFactors is an ATS (applicant tracking system: the software companies use to post jobs). Its public career sites ("RMK", Recruiting Marketing) are usually hosted on the company's own domain, such as `careers.payu.in/PayU`. This adapter does not use any JSON API: the one the newer sites call (`/services/recruiting/v1/jobs`) is disallowed by the sites' robots.txt (the file in which a site says what automated clients may fetch). Instead it reads the HTML that a browser would receive.

It works in two modes. **Search-page mode**: it fetches `{base}/search/?q=&startrow=N`, which lists jobs as table rows or tiles, and pages through using the "Results 1 – 25 of 312" label. **Sitemap mode**: if the search page has no server-rendered results (the site renders them in the browser), it reads job URLs from `{origin}/sitemap.xml`. Either way, it then fetches every job page and extracts the data from schema.org microdata (standard machine-readable tags) and the site's "joblayouttoken" label/value blocks ("Work Model: Hybrid", "Salary Range: ...").

It filters by the countries in `config.yaml` (`scrape.countries`) using the list row's location, the country code in the job URL (sitemap mode), and finally the job page itself. It also works out whether numeric dates on the site are day-first or month-first, but only when the site's own data proves it.

## Where it fits

- Picked by [registry.py](registry.md) when `company.platform == "SAP SuccessFactors"` and a site URL can be derived.
- Called by [scrape.py](../scrape.md) `run_company()`; output goes to [storage.py](../storage.md).
- Uses `microdata_job_posting` from [schema_org.py](schema_org.md), shared parsers from [base.py](base.md), and `PoliteClient.get_html` from [crawl/polite.py](../crawl/polite.md). Robots refusals (`RobotsDisallowed`) are turned into `AdapterError`.
- Reads `scrape.countries` via [settings.py](../settings.md).

## Functions and classes

### Constants
- `MAX_LIST_PAGES = 400`: stop paging the search list after this many pages.
- `SITEMAP_PROBE = 5`: in sitemap mode, give up if the first 5 job pages in a row carry no job data.
- `_RESERVED_PATHS`: first path segments that are not brand names (`search`, `job`, `go`, `sitemap.xml`, ...).
- `_LEGACY_HOST`: matches `career{N}.successfactors.com/.eu` and `jobs.sap.com`, whose robots.txt forbids crawling.
- `_ISO2`, `_ISO3`: country-code tables (2-letter codes end RMK location strings, e.g. "Odense, DK"; 3-letter codes appear in some job URL slugs, e.g. Wipro's `...-PHL-6000`).
- `_COUNT`: regex for "a – b of N" / "a to b of N".
- `_UNAVAILABLE`: "not available at this time" / "job is no longer available".
- `_JAVA_DATE`, `_NUMERIC_DATE`: date shapes (see `site_date`).

### `site_date(value, order=None) -> date | None`
- **What it does:** Parses dates as RMK sites show them: Java date strings ("Fri Oct 30 00:00:00 UTC 2026"), "Nov 5, 2026" / "27 Nov 2026" / ISO, and numeric `d/m/y` or `m/d/y` (also with `.`; two-digit years mean 20yy).
- **Numeric dates:** accepted only if one reading is impossible (13/10/2026 can only be 13 October), or if `order` (`"dmy"` / `"mdy"`) was proven for the whole site. Otherwise `None`.

### `numeric_date_order(values) -> str | None`
- **What it does:** Looks at all numeric dates on one site. If some have a first number above 12 and none a second number above 12, the site is `"dmy"`; the converse is `"mdy"`; otherwise `None` (unproven). This relies on a site rendering every date with the same template.

### `_date_text(raw) -> str | None`
The posting date text: list row `date`, else job-page property `date`, else label "Date", else a label like "Posting Date" / "Posted Date" / "Posting Start Date".

### `_norm(s)`
Lower-case, letters and digits only (for comparing brand names).

### `_site(company) -> (origin, brand) | None`
- **What it does:** Finds the career site. If `board_token` (`"host|..."`) points at a legacy SuccessFactors host, that wins. Otherwise uses `careers_url`, then `api_endpoint`: the origin (`https://host`) plus the first path segment as a "brand" (for multi-brand sites), unless that segment is reserved or contains a dot.

### `_text(node)`
Node text with whitespace collapsed and non-breaking spaces removed.

### `parse_list_page(html, origin) -> (rows, total)`
- **What it does:** Parses one search page. Supports two layouts:
  - table rows `tr.data-row`: title link `a.jobTitle-link`, `.jobLocation`, `.jobDate`, `.jobDepartment`, `.jobFacility`, `.jobShifttype`;
  - tiles `li.job-tile`: the link (or `data-url`), plus each `.section-field` whose second CSS class names the field (`dept` is renamed `department`) and whose `[id$="-value"]` element holds the value.
- **Returns:** a list of row dicts (`url`, `title`, `location`, `date`, ...) and the total from `.paginationLabel` / `#tile-search-results-label`, or `None`.

### `parse_job_page(html) -> dict | None`
- **What it does:** Parses one job page (after removing scripts and styles). Returns `None` if the page says the job is unavailable (and has no layout tokens) or has no title anywhere.
- **Returns:** `{"md": microdata, "props": {propertyid: text}, "labels": {label: text}, "description_html": ...}`. Each `.joblayouttoken` contributes a value under its `data-careersite-propertyid` and under its visible label (trailing colon stripped). Description tokens (property `description`, label "Description" or `itemprop="description"`) are joined in page order, because some sites split the description; empty ones (only invisible characters) are skipped. Falls back to the microdata description.

### `_country_of(text)`
Country from a location string: a trailing 2-letter code from `_ISO2` ("Pune, IN"), else whatever `parse_location` recognises. "+2 more" suffixes are ignored.

### `_slug_country(url)`
Country from a 3-letter code at the end of the job URL slug. The source notes this is usually right but a few Wipro jobs in India carry another country's code.

### `_code_country(code)`
A 2-letter code or a country name/abbreviation into a country name.

### `_label(labels, pattern) -> (label, value) | None`
First label whose text matches a regex (case-insensitive).

### `class SuccessFactorsAdapter`
`name = "successfactors"`; sets `last_note`.

#### `can_handle(company)`
`platform == "SAP SuccessFactors"` and `_site()` finds a URL.

#### `async fetch_jobs(company, client) -> list[RawJob]`
1. Resolve `(origin, brand)`. Legacy SuccessFactors-hosted sites raise `AdapterError` (robots.txt disallows them).
2. Fetch search page 0 at `{origin}/{brand}/search/?q=&startrow=0`. If it has no rows and a brand was used, retry at the site root.
3. **Brand detection:** if there is no brand and the job links on the root page use several first path segments, one of which matches the company name or slug (letters/digits only), switch to that brand so other brands' jobs are not attributed to this company.
4. **Search-page mode:** page with `startrow` = rows so far until the label's total is reached, a page adds no new URLs, a page returns non-200, or `MAX_LIST_PAGES` is hit.
5. **Sitemap mode** (no rows): read `<loc>` URLs containing `/job/` from `{origin}/sitemap.xml` (restricted to `{origin}/{brand}/job/` when a brand is known). Non-200 raises `AdapterError`.
6. **Country filter on the list** (if countries are configured): keep rows whose location's country is wanted or unknown. In sitemap mode (no location), also drop rows whose URL's 3-letter code names another country, without fetching them.
7. **Fetch each job page** (`detail=True`), parse with `parse_job_page`.
   - In sitemap mode, if the first 5 pages in a row yield nothing and nothing has been kept, raise `AdapterError` (the site renders job pages client-side too).
   - In sitemap mode, or when the fetch failed, an unparsed page is skipped. In search-page mode, a page that returned 200 but did not parse is still kept, with `detail=None` (the list row data is used).
   - With a parsed page, the job's country (`_country`) is checked again; jobs in another country are dropped.
8. `source_id` = the numeric id at the end of the URL (`/job/<slug>/<id>/`).
9. If `numeric_date_order` proves an order across the kept jobs, it is written into each `RawJob.listing["_numeric_date_order"]` (a derived value, not source data) so `normalize` can parse ambiguous dates.
10. `last_note` summarises mode, counts, filter drops, unavailable pages and the proven date order.

#### `_location(raw)` (static)
Location text: list row `location`, else property `location`, else microdata `streetAddress` or locality/region/country, else labels "City", "State/Province/Region", "Country...". Also returns the microdata and props dicts.

#### `_country(raw)`
Country: from the location text, else microdata `addressCountry` or property `country` codes, else the URL slug code.

#### `normalize(raw, company) -> Job`
See the mapping below.

## Data in and out

**Requests (all GET, HTML)**
- `{base}/search/?q=&startrow={N}` (list), where `base` = origin or origin + `/{brand}`.
- `{origin}/sitemap.xml` (fallback list).
- `{job URL}` = `{base}/job/{slug}/{id}/` (detail).

**Field mapping** (`row` = list row, `md` = microdata, `props`/`labels` = layout tokens)

| Job field | Source |
|---|---|
| `job_id` | numeric id from the URL, else the URL itself |
| `role_title` | `md.title` / `props.title` / label "Title" / `row.title` |
| `department` | `row.department` / `props.department` / `props.dept` / label "Department" or "Function" |
| `posted_date` | `_date_text` parsed by `site_date` (with the proven order), else `md.datePosted` |
| `closing_date` | `md.validThrough` |
| `location_raw`, city/state | `_location`; city falls back to `md.addressLocality` / `props.city` |
| `country` | `_country` |
| `workplace_type` | label like "Work Model" / "Workplace" / "Work Mode" / "Work Arrangement" / "Remote", else words in the location |
| `employment_type` | label like "Employment Type" / "Job Type" / "Position Type" / "Contract Type" / "Employee Type", else `shifttype` |
| salary fields | label "Salary" / "Compensation" / "Pay Range" / "CTC", parsed only with a currency or LPA marker |
| experience | label containing "Experience"; parsed range if possible, else the literal text |
| `description_html` | joined description tokens, else microdata description |
| `apply_url`, `source_url` | the job page URL |

Left null: `team`.

## Gotchas and limits

- `MAX_LIST_PAGES = 400` caps list paging (see report: other adapters use a 1000-page guard).
- Legacy `career{N}.successfactors.com` and `jobs.sap.com` sites are refused (robots.txt).
- Sitemap mode cannot read locations from the list, so it relies on the URL country code (rarely wrong) and then the job page.
- Rows kept in search-page mode with no parsed job page have no description; they are not marked `listing_only`, so storage treats them as full records (description fields are protected by storage's keep-if-missing rule, other fields are overwritten).
- Numeric dates such as `10/11/2025` stay unparsed (`posted_date` null, raw kept) unless the site proves its order.
