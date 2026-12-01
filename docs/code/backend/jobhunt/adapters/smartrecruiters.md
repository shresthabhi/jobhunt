# `backend/jobhunt/adapters/smartrecruiters.py`

**Source:** [smartrecruiters.py](../../../../../backend/jobhunt/adapters/smartrecruiters.py)
**In one sentence:** Reads the SmartRecruiters jobs that are reachable from a company's public careers page (not the API, which robots.txt forbids), and always marks the result as partial.

## What it does

SmartRecruiters is an ATS (applicant tracking system: the software companies use to post jobs). It has a JSON API, but its `robots.txt` (the file where a site says what automated clients may fetch) disallows every crawler except LinkedIn's. This project respects robots.txt, so the adapter does not use the API.

Instead it loads the public careers page `careers.smartrecruiters.com/{company}`. That page is server-rendered and contains links to some of the company's jobs; the rest sit behind a "show more" button that calls the forbidden API. The adapter collects the links it can see, then opens each job page and reads its schema.org `JobPosting` data (a standard way websites describe a job in machine-readable form; the module docstring says SmartRecruiters uses microdata, and the shared `job_posting` helper tries JSON-LD first, then microdata).

Because the list is never complete, the adapter sets `partial = True`. Storage then never marks a missing job as closed for these companies. The adapter also counts the job totals the page advertises and writes a note such as "12 job links reachable without the API of 40 advertised" to the run report.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "SmartRecruiters"` and `board_token` is set.
- Called by [scrape.py](../scrape.md), which reads `partial` and `last_note`; output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses `job_posting` and `posting_location` from [schema_org.py](schema_org.md) and the polite client from [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### `SmartRecruitersAdapter`
- `name = "smartrecruiters"`; class attribute `partial = True`.
- **`__init__()`:** sets `last_note = None`.
- **`can_handle(company)`:** platform `"SmartRecruiters"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - GET the careers page as HTML; non-200 raises `AdapterError`.
  - Find all unique links matching `https://jobs.smartrecruiters.com/{token}/{digits}...` in the raw HTML.
  - Sum the numbers in elements `.js-more-text`, `.opening-jobs-count` and `h3` whose whole text is "N job(s)", as the advertised total.
  - Set `last_note`.
  - For each link, GET the job page (`detail=True`); skip it silently if not 200. Extract the `JobPosting` dict. `source_id` = the first number after the token in the URL.
  - Returns `RawJob(listing=posting dict, page_html=page)`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Pages:** `GET https://careers.smartrecruiters.com/{board_token}`; `GET https://jobs.smartrecruiters.com/{board_token}/{id}-...` per job.
- **Field mapping (from the JobPosting data):**
  - `job_id` ← numeric id from the URL (or the whole URL if none).
  - `role_title` ← `title`; `posted_date` / raw ← `datePosted`; `employment_type` ← `employmentType`.
  - Location ← `posting_location(...)` (address locality / region / country), parsed.
  - `description_html` ← `description` + `responsibilities` + `qualifications`, joined; text derived.
  - `apply_url` and `source_url` ← the job page URL; `source_platform` = `"SmartRecruiters"`.
- **Left null:** department, team, closing date, salary; experience unless `finalize_job` finds it.

## Gotchas and limits

- Jobs behind "show more" are never fetched. This is deliberate (robots.txt).
- Because `partial` is always true, jobs that really closed are not marked closed automatically for these companies.
- The advertised count depends on the page's current markup; if the markup changes, the note just omits the "of N advertised" part.
