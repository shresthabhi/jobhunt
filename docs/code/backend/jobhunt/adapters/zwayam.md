# `backend/jobhunt/adapters/zwayam.py`

**Source:** [zwayam.py](../../../../../backend/jobhunt/adapters/zwayam.py)
**In one sentence:** Fetches jobs for Zwayam-hosted career sites from Zwayam's shared public search API, with no per-job requests.

## What it does

Zwayam is an Indian recruiting platform. Company career sites (for example `careers.coforge.com/coforge/`) load their jobs from one shared endpoint, `https://public.zwayam.com/jobs/search`, which takes a form with the career-site host (`domain`) and a JSON search criteria string (`filterCri`). It returns 10 jobs per call, plus `hasMoreData` and `totalCount`. The adapter pages through it, newest-modified first, until there is no more data. The search results already contain the description, so no detail requests are made.

If the run collects fewer jobs than `totalCount`, or would need more than 200 pages, it fails with an `AdapterError` marked "(partial)" rather than storing an incomplete list.

## Where it fits

- Picked by [registry.py](registry.md) when `platform == "Zwayam"` and `board_token` is set.
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md).
- Uses `progress.stage` (live progress text) from `crawl/progress.py`, `PoliteClient.post` ([crawl/polite.py](../crawl/polite.md)), [base.py](base.md) helpers.

## Functions and classes

### Constants
`API = "https://public.zwayam.com/jobs/search"`, `MAX_PAGES = 200`.

### `_site(company) -> (host, path) | None`
Splits `board_token` `"{career host}/{path}"` (e.g. `careers.coforge.com/coforge`). The path is used only to build public job URLs.

### `_num(v)`
Float or `None` (also for the string "None").

### `_records(v) -> list[dict]`
`jobLocationRecord` arrives as a list, or as a string holding a JSON list or a Python-literal list; all are accepted.

### `class ZwayamAdapter`
`name = "zwayam"`.

#### `async fetch_jobs(company, client) -> list[RawJob]`
Loop up to 200 pages: POST form `{"filterCri": json, "domain": host}` where the criteria are `paginationStartNo` (jobs so far), `selectedCall: "sort"`, `sortCriteria: modifiedDate descending`, `anyOfTheseWords: ""`. Each result's `_source` is a job; duplicates by `id` are dropped. Stops when a page adds nothing new or `hasMoreData` is false. Non-200 -> `AdapterError`. `source_url` = `https://{host}/{path}/jobview/{jobUrl}` (or the host root if no `jobUrl`).

#### `normalize(raw, company) -> Job`
See mapping.

## Data in and out

| Job field | Source |
|---|---|
| `job_id` | `id` |
| `role_title` | `jobTitle` |
| `department` | `departmentName` |
| `location_raw` | `location`, else `locAgg` |
| `country` | from `jobLocationRecord` when all records agree on one country |
| `city` | from `jobLocationRecord` when there is exactly one record with a city |
| `description_text` | `mediumDescriptionWithoutHtml` (full plain text) |
| `description_html` | `mediumDescription`, but dropped if its text is under 90% of the plain text's length (it is sometimes cut at 300 characters); if no `mediumDescription*` keys exist at all, `shortDescription` (as on Practo) |
| experience | `minYearOfExperience`/`minYrsOfExperience`, `maxYearOfExperience`/`maxYrsOfExperience`; raw text `yrsOfExperience` only if a number exists |
| `source_url`, `apply_url` | the jobview URL |

Left null: `posted_date` (Zwayam has creation/approval/modification times but no labelled posting date), `closing_date`, `employment_type`, salary, `team`. Unlabelled custom fields like `text2="Onsite"` are not mapped (in Indian IT, "onsite" often means "at the client's site").

## Gotchas and limits

- No country filter.
- More than 200 pages (about 2,000 jobs) fails the run as partial; see report.
