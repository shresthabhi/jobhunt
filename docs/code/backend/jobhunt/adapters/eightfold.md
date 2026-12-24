# `backend/jobhunt/adapters/eightfold.py`

**Source:** [eightfold.py](../../../../../backend/jobhunt/adapters/eightfold.py)
**In one sentence:** Fetches jobs from Eightfold AI career sites through their "PCSX" JSON API, one search per configured country.

## What it does

Eightfold AI is a career-site / ATS (applicant tracking system: the software companies use to post jobs) vendor used by companies such as Amdocs and Microsoft. Its newer sites expose a JSON API under `/api/pcsx/`. This adapter searches positions 10 at a time (newest first), then fetches each position's details for the full description.

For each country in `config.yaml` (`scrape.countries`) it runs a separate search with `location={country}`. This is needed because, without a location, the server guesses one from the caller's IP address and defaults to a US city. Results are then checked on our side: positions with no location in the requested country are dropped and counted in the note.

Robots.txt on Eightfold hosts disallows "/" but explicitly allows `/api/pcsx` and `/careers`, so only those are used. The older `/api/apply/v2` API answers 403 on these sites.

## Where it fits

- Picked by [registry.py](registry.md) when `platform == "Eightfold"` and `board_token` contains `|`.
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md).
- Uses [base.py](base.md) parsers, `PoliteClient` ([crawl/polite.py](../crawl/polite.md)), `load_user_config` ([settings.py](../settings.md)), both in `fetch_jobs` and in `normalize`.

## Functions and classes

### Constants
- `MAX_PAGES = 500`: per country, stop after 500 search pages (10 positions each).
- `_ISO2`: configured country name -> 2-letter code as used in `standardizedLocations` ("Pune, MH, IN").

### `_in_country(p, country) -> bool`
`True` if a `standardizedLocations` entry ends with the country's 2-letter code, or a `locations` entry contains the country name as a whole word.

### `_epoch_s(v) -> (raw, date)`
Converts `postedTs` (epoch **seconds**, verified against live job pages per the source comments) to a UTC date. Returns the raw value as text either way.

### `_work_site(text) -> str | None`
Microsoft-style "Work site" text: anything with "remote" -> remote; "N days / week in-office" -> remote (0), hybrid (1-4), onsite (5); "Fully on-site" -> onsite. Used because `workLocationOption` says "onsite" for all of these.

### `_first(v)`
First element of a list (or the value), cleaned.

### `_job_ids(positions, company) -> {position id: job id}`
Normally the position id. With `|requisition` in the board token it is the employer's requisition number (`displayJobId`). Micron, NVIDIA and Applied Materials moved here from Workday, which used the same numbers, so their stored jobs carry over. If a number repeats, only the lowest position id gets it.

### `class EightfoldAdapter`
`name = "eightfold"`; sets `last_note`.

#### `can_handle(company)`
`platform == "Eightfold"` and `board_token` has the form `"{host}|{domain}"` (e.g. `jobs.amdocs.com|amdocs.com`), optionally followed by `|requisition`.

#### `async fetch_jobs(company, client) -> list[RawJob]`
- Inner `search(location, start)`: `GET https://{host}/api/pcsx/search?domain={domain}&query=&location={loc}&start={N}&sort_by=timestamp`. Robots refusal, non-200, non-JSON, or a response without a `data` object raise `AdapterError`.
- For each country (or one empty location if none configured), page until a page is empty, `start >= data.count`, or `MAX_PAGES`. Positions are merged by `id`.
- One detail request per position (`detail=True`): `GET .../api/pcsx/position_details?position_id={id}&domain={domain}&hl=en`; failures leave `detail=None`.
- `source_url`: detail `publicUrl`, else `https://{host}{positionUrl}`.
- `last_note`: per country, positions listed and dropped, then the unique count.

#### `normalize(raw, company) -> Job`
See mapping.

## Data in and out

| Job field | Source |
|---|---|
| `job_id` | position `id`, or `displayJobId` with a `\|requisition` token (see `_job_ids`) |
| `role_title` | `name` |
| `department` | `department` |
| `posted_date` / `_raw` | `postedTs` as epoch seconds |
| `location_raw` | `locations[]` de-duplicated and joined with "; ", else the chosen standardized location |
| city/state/country | one `standardizedLocations` entry, preferring one in a configured country and one written in plain ASCII (Eightfold sometimes lists a native-script duplicate first); country falls back to the last part looked up in `COUNTRIES` |
| `workplace_type` | `_work_site(efcustomTextWorkSite)`, else `workLocationOption` |
| `employment_type` | `efcustomTextEmploymentType` |
| `description_html` | detail `jobDescription` |
| `apply_url` | detail `positionUserActions.applyAction.applyUrl`, else `source_url` |

Left null: `team`, `closing_date`, salary.

## Gotchas and limits

- `MAX_PAGES = 500` per country is a hard stop; see report.
- Fields starting `efcustom` are tenant-specific custom fields; other tenants may not have them.
- `normalize` re-reads `config.yaml`, so changing `scrape.countries` between fetch and normalize would change which standardized location is preferred (only matters in theory).
