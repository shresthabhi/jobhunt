# `backend/jobhunt/adapters/keka.py`

**Source:** [keka.py](../../../../../backend/jobhunt/adapters/keka.py)
**In one sentence:** Reads every active job on a company's Keka Hire careers portal with one API call, and keeps salary only when the company shows it publicly.

## What it does

Keka is an Indian HR platform; Keka Hire is its ATS (applicant tracking system: the software companies use to post jobs). Each company's portal lives at `{token}.keka.com/careers`. The portal's own page calls a JSON endpoint that returns every active job, with full description, in one response. Keka's `robots.txt` (the file where a site lists what crawlers may fetch) blocks everything except `/careers`, and both endpoints used here are under `/careers`.

Keka's API returns a salary range for every job, often a meaningless `0 - 0`. The public portal only shows salary when the company has switched on the "salaryRange" field. To store only what the company actually publishes, the adapter makes a second call for the portal settings and keeps salary only when that field is enabled and the amounts are non-zero.

Some Keka fields are free text typed by the company (experience, city), so the adapter is cautious: experience becomes numbers only for clear ranges ("2 - 5 Years") or minimums ("8+"); a placeholder date of year 0001 is ignored; obviously wrong city values are dropped.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Keka"` and `board_token` is set (several via [overrides.yaml](overrides.md): Niyo, SISA, Magenta Mobility, Marut Dronetech, MosChip).
- Called by [scrape.py](../scrape.md), which also shows `last_note`; output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses `COUNTRIES`, `INDIAN_CITIES`, `STATE_ABBR` and helpers from [base.py](base.md); `PoliteClient` and `RobotsDisallowed` from [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### Constants
- `JOB_TYPES = {1: "Part-time", 2: "Full-time"}` (Keka's `jobType` codes, taken from the portal's own script).
- `SALARY_PERIODS = {1: "hour", 3: "month", 4: "year"}` (code 2, bi-weekly, has no equivalent and is left empty; 0 means not available).
- `_EXP_RANGE`, `_EXP_PLUS`: patterns for a whole experience value that is a range (`1-3`, `2 - 5 Years`, `3 to 6 yrs`) or a minimum (`8+`, `5+ years`).

### `_experience(raw) -> (raw, min, max)`
- Empty values or values without a digit (`N/A`, `Fresher`) give `(None, None, None)`, so `finalize_job` can still search the description. A range with min ≤ max ≤ 40 gives both numbers; `N+` gives a minimum. Anything else with a digit (e.g. a bare `5`) is stored as raw text only, because "5" could mean "at least 5" or "exactly 5".

### `_published(value) -> (raw, date)`
- Parses `publishedOn`. Dates before the year 2000 (Keka uses `0001-01-01T00:00:00` for "unset") give `(None, None)`.

### `_city(loc) -> str | None`
- Takes `city`; drops empty, `NA`, or values that are actually a country name. "Delhi, India" is cut to "Delhi". All-caps or all-lower-case values become Title Case.

### `_state(loc) -> str | None`
- Takes `state`. Values of three characters or fewer are treated as codes and looked up in `STATE_ABBR`; unknown codes give `None`.

### `_country(loc) -> str | None`
- `countryName` if present, else `countryCode` looked up in `COUNTRIES`.

### `KekaAdapter`
- `name = "keka"`.
- **`__init__()`:** `last_note = None`.
- **`can_handle(company)`:** platform `"Keka"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - GET the active-jobs endpoint. A robots.txt refusal becomes `AdapterError`. If Keka redirected to a URL containing `TenantNotFound`, raises "Keka tenant '...' does not exist". Non-200, non-JSON, or a non-list body raise `AdapterError`.
  - GET the portal settings; if they load, read `jobListingSetting.jobFields`. Failures here are ignored (salary then counts as hidden).
  - Sets `last_note`, e.g. "13 active jobs (no server-side location filter); salary hidden on portal".
  - Returns a `RawJob` per job with an `id`: `source_url` = `https://{token}.keka.com/careers/jobdetails/{id}`, `detail = {"show_salary": bool}`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Endpoints:**
  - `GET https://{board_token}.keka.com/careers/api/jobs/default/active` → list of jobs (no paging, no filters).
  - `GET https://{board_token}.keka.com/careers/api/organization/default/careerportalinfo` → portal settings.
- **Field mapping:**
  - `job_id` ← `id`; `role_title` ← `title`; `department` ← `departmentName`.
  - `posted_date` / raw ← `publishedOn` via `_published`.
  - Location: `location_raw` = each `jobLocations[].name` (or its cleaned city) joined with "; ". City = a well-known Indian city found by parsing that text, else the first location's cleaned `city`, else the parsed city (the code notes the free-text city field has typos). State = first location's `state` via `_state`, else parsed. Country = first location's `countryName`/`countryCode`, else parsed. Workplace ← parsed from the location text.
  - `employment_type` ← `jobType` via `JOB_TYPES`.
  - Experience ← `experience` via `_experience`.
  - Salary (only if the portal shows salary and min or max is non-zero): `salary_raw` ← `salaryRangeFormat` (or built as "CUR min - max"), `salary_min`/`salary_max` ← `salaryRange.minimum`/`maximum` (0 becomes empty), `salary_currency` ← `salaryRange.currency`, `salary_period` ← `salaryPeriod` via `SALARY_PERIODS`.
  - `description_html` ← `description`; text derived.
  - `apply_url` and `source_url` ← job details URL; `source_platform` = `"Keka"`.
- **Left null:** team, closing date.

## Gotchas and limits

- No location filter on Keka's side: every active job is returned, in any country.
- The salary rule means two jobs with the same API data may differ in what is stored, depending on the company's portal setting; this is intended.
