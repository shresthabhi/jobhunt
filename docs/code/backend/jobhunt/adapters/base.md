# `backend/jobhunt/adapters/base.py`

**Source:** [base.py](../../../../../backend/jobhunt/adapters/base.py)
**In one sentence:** Defines the shared data shapes every adapter speaks (`CompanyRef`, `RawJob`, `Job`), the adapter contract (`JobAdapter`), and the small text parsers (dates, locations, employment type, experience, salary) that all adapters use to turn messy source data into clean fields.

## What it does

An *adapter* is the piece of code that knows how to read jobs from one ATS (applicant tracking system: the software companies use to post jobs, such as Greenhouse or Workday). There are around 30 adapters, and every one of them needs the same building blocks: a description of the company to fetch, a container for the untouched source data, a common output format, and helpers to read dates, places, salaries and so on. This file holds all of those shared building blocks so each adapter stays short and they all behave the same way.

The file has one strict rule, written at the top: **a parser returns `None` unless the value is literally present and unambiguous.** Nothing is estimated. If a salary has no currency, the numbers are not stored. If a date could be read as either day/month or month/day, it is not stored. If a location word is not recognised, that part stays empty. This is why many `Job` fields are often `None`: an empty field means "the source did not say clearly", never "we guessed".

The flow through this file is: the scraper builds a `CompanyRef` for a company; the adapter fetches and returns a list of `RawJob` (the source data, unchanged); the adapter's `normalize` turns each `RawJob` into a `Job` using the helpers here; and finally `finalize_job` applies the same clean-up to every `Job` regardless of which adapter produced it.

## Where it fits

- Imported by every adapter module in this folder (see the [folder README](README.md)).
- [registry.py](registry.md) uses `JobAdapter` and `CompanyRef` to pick an adapter for a company.
- [runner.py](runner.md) builds `CompanyRef` objects from database `Company` rows.
- [scrape.py](../scrape.md) calls `adapter.fetch_jobs(...)`, then `finalize_job(adapter.normalize(raw, ref))` for each raw job, then hands both lists to [storage.py](../storage.md). It also catches `AdapterError` and records it as the company's failure reason.
- [manual_import.py](../manual_import.md) and [record_fixture.py](record_fixture.md) also call `finalize_job`.
- [storage.py](../storage.md) reads `RawJob.listing_only` and writes `Job` fields into the `jobs` table and the per-job folder (`job.json`, `description.txt`, `raw_response.json`, ...).
- Depends on `PoliteClient` from [crawl/polite.py](../crawl/polite.md) (only as a type in the adapter contract), `pydantic` (data models with type checking) and `selectolax` (a fast HTML parser).
- No database or file access of its own.

## Functions and classes

### `CompanyRef` (class)
- **What it does:** Everything an adapter needs to know about one company, as a plain data object. It is deliberately separate from the database model (`models.Company`) so adapters never touch the database.
- **Fields:**
  - `name`: the company's display name (also used in fallback ids and stored on every job).
  - `slug`: a URL/file-safe short name; used for folder names and for finding `custom_configs/{slug}.yaml`.
  - `platform`: the detected ATS name, e.g. `"Greenhouse"`, `"Workday"`, `"Own site"`. Most adapters' `can_handle` checks this.
  - `board_token`: the company's identifier on that platform (Greenhouse board name, Keka subdomain, `"host|tenant|site"` for Workday, and so on). Its meaning is defined by each adapter.
  - `api_endpoint`, `careers_url`: extra URLs found during discovery.
  - `last_success_at`, `known_ids`: *incremental-scrape hints*. They default to empty. [scrape.py](../scrape.md) fills them only for adapters listed in `INCREMENTAL_ADAPTERS` (currently only `workday`): the end time of the company's last successful run and the set of job ids already stored with a description. An adapter can use them to skip re-downloading detail pages it already has.

### `RawJob` (class)
- **What it does:** Holds the unmodified source data for one posting, so it can be saved as `raw_response.json` and re-normalised later.
- **Fields:**
  - `source_id`: the job's id on the source (may be `None`).
  - `source_url`: the public job page URL (may be `None`).
  - `listing`: the list entry as a dict (the item from the "all jobs" response).
  - `detail`: optional dict from a per-job detail request (or anything else the adapter wants to pass to `normalize`, e.g. Keka passes a `show_salary` flag here).
  - `page_html`: the HTML of the job page, for adapters that scrape HTML.
  - `attachments`: URLs of linked job-description files (PDFs etc.); the scraper downloads them.
  - `listing_only`: `True` when the adapter deliberately read only the list entry and skipped the detail. [storage.py](../storage.md) then keeps an existing job row's fields and files unchanged and only marks it as "seen" this run. Used by incremental adapters so a skipped detail does not wipe a stored description.

### `Job` (class)
- **What it does:** The single normalised format every adapter produces. Its fields map onto the `jobs` table columns.
- **Fields (all optional except `job_id`, `company_name`, `source_platform`):**
  - Identity: `job_id` (unique within the company), `company_name`, `source_platform`, `source_url`, `apply_url`.
  - Role: `role_title`, `department`, `team`.
  - Dates: `posted_date` / `posted_date_raw`, `closing_date` / `closing_date_raw`. The `_raw` version keeps the original text so nothing is lost when parsing fails.
  - Location: `location_raw`, `city`, `state`, `country`, `workplace_type` (`remote` / `hybrid` / `onsite`).
  - `employment_type` (e.g. `Full-time`, `Contract`).
  - Experience: `experience_raw`, `experience_min_years`, `experience_max_years`.
  - Salary: `salary_raw`, `salary_min`, `salary_max`, `salary_currency`, `salary_period`.
  - Description: `description_text`, `description_html`.
  - `attachments`: list of attachment URLs.

### `AdapterError` (exception)
- **What it does:** Raised by an adapter with a human-readable reason when it cannot fetch a company (e.g. `"HTTP 404 from https://..."`). [scrape.py](../scrape.md) records the message as the company's error; if the text mentions Cloudflare, captcha, bot protection or HTTP 403 the run is classed `BLOCKED`, otherwise `FAILED`.
- **Notes:** Many adapters raise it with "(partial)" in the message when they could only get part of a list. Raising means the whole company fails for that run and nothing is saved; this is different from the `partial` attribute described below, which saves what was fetched.

### `JobAdapter` (protocol)
- **What it does:** The contract every adapter class follows. A *protocol* is a description of required methods; adapters do not inherit from it, they just have the same shape.
- **Members:**
  - `name: str`: short adapter id (e.g. `"greenhouse"`), shown in reports and used by `--adapter` filters.
  - `can_handle(company) -> bool`: "is this company mine?". Usually `platform == "X" and board_token is set`, or "a `custom_configs/{slug}.yaml` of my type exists".
  - `async fetch_jobs(company, client) -> list[RawJob]`: does all network work through the polite HTTP client (rate limits, robots.txt, caching).
  - `normalize(raw, company) -> Job`: pure conversion, no network.
- **Optional attributes used by other code (not part of the protocol, read with `getattr`):**
  - `priority` (default 0): sort key in [registry.py](registry.md); higher runs later. Config-driven adapters use 5, `generic_browser` uses 10.
  - `partial` (default False): if `True` after `fetch_jobs`, storage will not mark missing jobs as closed, because the list may be incomplete.
  - `last_note`: a short text note shown in run reports (e.g. "12 job links reachable of 40 advertised").

### `fallback_job_id(company_name, url) -> str`
- **What it does:** Builds a stable id when a source has none: `"h"` + the first 16 hex characters of a SHA-1 hash of `"company|url"`.
- **Side effects:** none.
- **Notes:** The same company and URL always give the same id, so a job keeps its identity across runs.

### `clean(v) -> str | None`
- **What it does:** Converts any value to a trimmed string; returns `None` for `None` or an empty/blank string. Used everywhere to avoid storing `""`.

### `plain(v) -> str | None`
- **What it does:** Decodes HTML entities in a plain-text field (`&#8211;` becomes `–`, `&amp;` becomes `&`). Only runs when the text contains `&`.
- **Notes:** For titles, departments and locations only. Never for HTML, where decoding would turn escaped text into real tags.

### `html_to_text(fragment) -> str | None`
- **What it does:** Turns an HTML job description into readable plain text.
- **Steps:** if the HTML was double-escaped (contains `&lt;` but no `<`, a Greenhouse habit) it is unescaped first; `<script>` and `<style>` are removed; `<br>` becomes a newline; text is joined with newlines between elements; runs of spaces/tabs/non-breaking spaces are collapsed; consecutive blank lines are reduced to one.
- **Returns:** the text, or `None` if empty.

### `unescape_html(fragment) -> str | None`
- **What it does:** Undoes double-escaping of an HTML fragment (same `&lt;`-without-`<` test as above); otherwise returns it unchanged. Used before storing `description_html`.

### `parse_date(value, *, epoch_ms=False) -> date | None`
- **What it does:** Reads a machine date.
- **Inputs:** an ISO-8601 string (`2026-11-05`, `2026-11-05T10:00:00Z`, with or without timezone), or, with `epoch_ms=True`, a number of milliseconds since 1 Jan 1970 (UTC).
- **Returns:** a calendar date, or `None` for empty, unparseable or impossible values. If full ISO parsing fails, it tries just the first 10 characters as `YYYY-MM-DD`.

### `parse_human_date(value) -> date | None`
- **What it does:** Reads dates written for people: `05 Nov 2026`, `5th November, 2026`, `Nov 5, 2026`, `November 5th 2026`, plus anything `parse_date` accepts.
- **Notes:** Purely numeric forms like `05/11/2026` return `None`, because they could mean 5 November or 11 May. Relative dates ("3 days ago") also return `None`.

### Location constants
- `INDIAN_STATES`: lower-case names of Indian states and union territories (includes `delhi` and `new delhi`).
- `STATE_ABBR`: two-letter Indian state codes to names (`ka` → Karnataka, `ts`/`tg` → Telangana, ...).
- `COUNTRIES`: lower-case country names and common codes to display names (`in`/`ind`/`india` → India, `us`/`usa` → United States, `uk` → United Kingdom, and about 25 others).
- `INDIAN_CITIES`: about 40 well-known Indian cities and old/new name pairs (Bengaluru/Bangalore, Gurugram/Gurgaon, ...).
- These lists are India-focused: the project targets jobs in India. A city outside India is only recognised by the "first part of a multi-part string" rule below.

### `Location` (class)
- Result of `parse_location`: `raw`, `city`, `state`, `country`, `workplace_type`, all optional.

### `workplace_from_text(*texts) -> str | None`
- **What it does:** Looks for workplace words in any of the given texts (lower-cased, whole words). Order of checks: `hybrid` → `"hybrid"`; `remote`, `work from home`, `wfh`, `anywhere` → `"remote"`; `onsite`/`on-site`, `in-office`, `work from office`, `wfo` → `"onsite"`. Otherwise `None`.

### `normalize_workplace(value) -> str | None`
- **What it does:** Maps a structured workplace field from an API to the three standard values. Removes underscores, dashes and spaces first, so `ON_SITE`, `on-site`, `On Site` all become `"onsite"`. Accepts `remote`, `fullyremote`, `telecommute`, `hybrid`, `onsite`, `inoffice`, `office`, `onpremise`. Anything else gives `None`.

### `parse_location(raw, workplace=None) -> Location`
- **What it does:** Splits a location string like `"Bengaluru, Karnataka, India"` into city, state and country, filling only the parts it can identify.
- **Inputs:** `raw` location text; optional `workplace` already known from a structured field (if not given, it is guessed from the raw text with `workplace_from_text`).
- **How it works:**
  1. Multi-location strings are cut to the first location. Separators recognised: `;`, `|`, `/`, ` or `, `+2 more`, and `&` between a lower-case and an upper-case letter (`Delhi&Mumbai`).
  2. A trailing `(Remote)`, `(Hybrid)`, `(On-site)` or `(WFH)` is removed.
  3. The rest is split on commas and on ` - `.
  4. Each part has a leading or trailing workplace word stripped ("India Remote" → "India"), then is matched: a known Indian city in first position → city (and country India); a known country → country; a known Indian state → state (and India); a two-letter state code → state, but only when there is more than one part (so "IN" alone is not mistaken for a state); a known Indian city in a later position → city.
  5. If no city was found, the first part becomes the city only when there are at least two parts and the first part is not a country, a state, a workplace word, "multiple"/"various"/"anywhere"/"location", does not contain a digit, and is not a region like "North East", "South Zone" or "Pan India".
- **Returns:** a `Location`. `raw` is always the cleaned input string (the full multi-location text, not just the first location).
- **Notes:** City and state names that are all upper-case or all lower-case are converted to Title Case; mixed case is kept as written.

### `normalize_employment_type(value) -> str | None`
- **What it does:** Maps an employment-type field to a short standard label.
- **Rules, in order:** placeholder and workplace words (`all`, `other`, `n/a`, `select`, `remote`, `onsite`, `hybrid`, `wfh`, `walk in`, ...) → `None`; contains `intern` → `Internship`; `contract`/`consult`/`freelance` → `Contract`; `part` → `Part-time`; `temp` → `Temporary`; `full`, or exactly `permanent`/`regular`/`employee` → `Full-time`; anything else is returned trimmed but otherwise unchanged.

### `parse_experience(*texts, structured=None) -> (raw, min, max)`
- **What it does:** Finds the years of experience a job asks for.
- **Inputs:** any number of texts (usually title and description); optional `structured=(min, max)` pair from an API.
- **How it works:** If `structured` has any non-empty value, it wins: numbers are converted to floats and `raw` becomes e.g. `"2-5 years"` (or `"?-5 years"` for a missing side). Otherwise each text is split into fragments at `.`, newline, `;` and `•`. A fragment is only considered if it is at most 300 characters and mentions `experience`, `exp` or `yrs`. Inside it, a range such as `3-5 years`, `3 to 5 yrs` or `3+ - 5 years` is taken (only if min ≤ max ≤ 40); otherwise a minimum such as `5+ years`, `minimum 5 years`, `at least 3 years` (only if ≤ 40).
- **Returns:** `(matched_text, min, max)` or `(None, None, None)`.
- **Notes:** Requiring the word "experience" in the same short fragment avoids reading "founded 10 years ago" as a requirement.

### `Salary` (class)
- Result of `parse_salary_text`: `raw`, `min`, `max`, `currency`, `period`.

### `parse_salary_text(raw) -> Salary`
- **What it does:** Reads an explicit salary string, e.g. `"₹10-15 LPA"` or `"$80k - $100k per year"`.
- **How it works:** Commas are removed. It needs either a currency marker (`₹`, `$`, `€`, `£`, `INR`, `USD`, `EUR`, `GBP`, `Rs`) or an Indian lakh marker (`LPA`, `lakh(s)`, `lakh per annum`, `lac(s)`); without one, only `raw` is kept. Lakh markers multiply by 100,000 and set currency INR and period year. Otherwise a `k` right after a number multiplies by 1,000. The period is set from words like `per annum`, `/yr`, `annual`, `p.a.` (year), `per month`, `monthly` (month), `per hour`, `hourly` (hour). The first two numbers become min and max.
- **Notes:** The first two numbers in the string are taken, whatever they are; a string with an unrelated number before the amounts would be misread. It is only meant for fields that are clearly a salary.

### `finalize_job(job) -> Job`
- **What it does:** The shared last step applied to every adapter's output (called by [scrape.py](../scrape.md), [manual_import.py](../manual_import.md) and [record_fixture.py](record_fixture.md)).
- **Steps:**
  1. Decode HTML entities in `role_title`, `department`, `team` and `location_raw` (`plain`).
  2. If the adapter set neither `experience_raw` nor `experience_min_years`, run `parse_experience` on the title and the plain-text description.
  3. If there is HTML but no plain-text description, derive the text with `html_to_text`.
  4. If `workplace_type` is unknown, look for workplace words in the location and title.
- **Returns:** the same `Job` object (changed in place).
- **Side effects:** none outside the object.
- **Notes:** Step 2 uses `description_text` before step 3 fills it, so for an adapter that set only `description_html`, experience is searched only in the title. In practice almost every adapter sets both description fields itself.

## Data in and out

- No network, database or file access. All functions are pure transformations of the values passed in.

## Gotchas and limits

- The location, state and city lists are hand-maintained and India-centred. Unknown places are left empty rather than guessed.
- `parse_location` keeps only the *first* location of a multi-location string in city/state/country; `location_raw` still has all of them.
- `normalize_employment_type` returns unrecognised values as-is (trimmed), so the column can contain source-specific labels such as "Individual Contributor"; some adapters (e.g. [klimb.py](klimb.md)) filter further.
- The `partial`, `priority` and `last_note` attributes are conventions read with `getattr`; they are not declared in `JobAdapter`.
