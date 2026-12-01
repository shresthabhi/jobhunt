# `backend/jobhunt/adapters/peoplestrong.py`

**Source:** [peoplestrong.py](../../../../../backend/jobhunt/adapters/peoplestrong.py)
**In one sentence:** Fetches jobs from PeopleStrong candidate portals via their JSON API, keeping only the fields the public job page shows.

## What it does

PeopleStrong is an Indian HR platform whose career portals live at `{company}.peoplestrong.com`. The adapter lists jobs 50 at a time with a POST request, then fetches each job's detail for the description and employment type.

The detail response also contains internal data (salary budget, recruiter names and emails). The adapter deliberately copies only `jobDescription` and `employmentType` out of it, so nothing internal is stored.

## Where it fits

- Picked by [registry.py](registry.md) when `platform == "PeopleStrong"` and `board_token` (the portal host) is set.
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md).
- Uses `PoliteClient` ([crawl/polite.py](../crawl/polite.md)), `progress.stage`, [base.py](base.md) helpers.

## Functions and classes

### Constants
`API = "/api/cp/rest/altone/cp"`, `PAGE = 50`, `MAX_PAGES = 40`, `_EXP` (regex "N - M years").

### `class PeopleStrongAdapter`
`name = "peoplestrong"`.

#### `async fetch_jobs(company, client) -> list[RawJob]`
- List: `POST https://{host}/api/cp/rest/altone/cp/jobs/v1?offset={N}&limit=50` with body `{}`; collects `response[]`, reads `totalRecords`. Stops on a short page or when the total is reached. Non-200 -> `AdapterError`. More than 40 pages, or fewer jobs than `totalRecords`, -> `AdapterError` "(partial)".
- Detail per job: `GET .../job/{jobCode}/v2?part=basic,descriprion&isReqId=false` (`detail=True`; "descriprion" is the API's own spelling). `/` in a job code becomes `_`. Jobs with no `jobCode` are skipped.
- `source_url` = `jobDetailUrl`, else `https://{host}/job/detail/{code}`.

#### `normalize(raw, company) -> Job`
See mapping.

## Data in and out

| Job field | Source |
|---|---|
| `job_id` | `jobCode` |
| `role_title` | `jobTitle`, else `designation` |
| `department` | `organizationUnitComplete` |
| `posted_date` / `_raw` | `jobPostedDate` (the "Posted On" date on the page) |
| `closing_date` / `_raw` | `jobClosureDate` |
| `location_raw` | `locationHierarchyComplete`, else `locationHierarchy` (e.g. "India>Karnataka>Bangalore") |
| country/state/city | first level is the country; deeper levels fill state/city only if a level is a known state or city (never by position) |
| `employment_type` | detail `employmentType` |
| experience | `expRange`; numbers only for the exact shape "N - M years" |
| `description_html` | detail `jobDescription` |
| `source_url`, `apply_url` | as above |

Left null: `team`, salary, `workplace_type` (unless the shared `finalize_job` finds a workplace word in the location or title).

## Gotchas and limits

- More than 2,000 jobs (40 x 50) fails the run as partial; see report.
- Internal detail fields are intentionally discarded.
