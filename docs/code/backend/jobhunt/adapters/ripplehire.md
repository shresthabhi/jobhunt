# `backend/jobhunt/adapters/ripplehire.py`

**Source:** [ripplehire.py](../../../../../backend/jobhunt/adapters/ripplehire.py)
**In one sentence:** Fetches jobs from RippleHire career sites through the same public endpoints the career page uses.

## What it does

RippleHire is an Indian recruiting platform; each company's career site is at `{company}.ripplehire.com` and is identified by a "career-site token". The adapter POSTs a search form (100 jobs per page, all jobs via the `*:*` query) and then GETs each job's detail for the full description and the posting date.

## Where it fits

- Picked by [registry.py](registry.md) when `platform == "RippleHire"` and `board_token` is `"{host}|{token}"` (stored by discovery).
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md).
- Uses `PoliteClient` ([crawl/polite.py](../crawl/polite.md)), `progress.stage`, [base.py](base.md) helpers.

## Functions and classes

### Constants
`PAGE = 100`, `MAX_PAGES = 100`, `_EXP` ("N - M years"/"yrs").

### `split_token(board_token) -> (host, token) | None`
Splits on the first `|`; both parts must be non-empty.

### `class RippleHireAdapter`
`name = "ripplehire"`.

#### `_page_url(host, token, seq)`
Human job page: `https://{host}/candidate/?token={token}&source=CAREERSITE#detail/job/{seq}`.

#### `async fetch_jobs(company, client) -> list[RawJob]`
- List: `POST https://{host}/candidate/candidatejobsearch`, form `careerSiteUrlParams` = JSON `{page, search: "*:*", token, source: "CAREERSITE", pagesize: 100}`, `lang=en`. Non-200 or `errorStatus` other than success -> `AdapterError`. Stops on a short page or when `totalJobCount` is reached. More than 100 pages, or fewer than the total -> `AdapterError` "(partial)".
- Detail per job (`jobSeq`, else `jobId`): `GET https://{host}/candidate/candidatejobdetail?token=..&jobSeq=..&source=CAREERSITE&lang=en` -> `jobVO`. Non-JSON bodies are tolerated (`detail=None`).

#### `normalize(raw, company) -> Job`
Detail first, then listing; null characters and the form placeholder "Select Location" count as empty.

## Data in and out

| Job field | Source |
|---|---|
| `job_id` | `jobSeq` (else `jobId`) |
| `role_title` | `jobTitle` |
| `posted_date` | detail `publishDetails.CAREER_SITE` (ISO), else `jobPostingDate` parsed as a human date ("05 Nov 2026") |
| `location_raw` | `locations`, else `jobLocation` |
| `employment_type` | `jobTypeCustom3` |
| experience | `jobReqExp`; numbers only for "N - M years" |
| `description_html` | `jobDesc` plus `<h3>Skills</h3>` + `jobSkills` when present |
| `source_url`, `apply_url` | `_page_url` |

Left null: `department`, `team`, `closing_date`, salary.

## Gotchas and limits

- More than 10,000 jobs (100 x 100) fails the run as partial.
- No country filter.
