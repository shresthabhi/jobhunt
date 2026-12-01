# `backend/jobhunt/adapters/ashby.py`

**Source:** [ashby.py](../../../../../backend/jobhunt/adapters/ashby.py)
**In one sentence:** Reads a company's Ashby job board, including salary information, with one request to Ashby's public posting API.

## What it does

Ashby is an ATS (applicant tracking system: the software companies use to post jobs). Its public "posting API" returns every job on a company's board in one response, with full description and, when asked (`includeCompensation=true`), the pay range. The adapter makes that request, drops jobs marked as not listed, and converts each job to the shared `Job` format.

Location is built from the main location plus any secondary locations. If the text parser cannot work out city, state or country, the structured postal address Ashby provides fills the gaps.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Ashby"` and `board_token` is set.
- Called by [scrape.py](../scrape.md); output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### `AshbyAdapter`
- `name = "ashby"`.
- **`can_handle(company)`:** platform `"Ashby"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:** one GET; keeps jobs where `isListed` is true or missing. `source_id` = `id`, `source_url` = `jobUrl`. Non-200 raises `AdapterError`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Endpoint:** `GET https://api.ashbyhq.com/posting-api/job-board/{board_token}?includeCompensation=true` → `{"jobs": [...]}`. No paging.
- **Field mapping:**
  - `job_id` ← `id`; `role_title` ← `title`; `department` ← `department`; `team` ← `team`.
  - `posted_date` / raw ← `publishedAt`.
  - Location ← `location` and each `secondaryLocations[].location`, joined with "; ". Workplace type ← `workplaceType`, or `remote` if `isRemote` is true. Missing city/state/country are filled from `address.postalAddress` (`addressLocality`, `addressRegion`, `addressCountry`).
  - `employment_type` ← `employmentType`.
  - Salary: `salary_raw` ← `compensation.scrapeableCompensationSalarySummary` or `compensationTierSummary`. Min, max, currency and period come from the first `compensation.summaryComponents` entry whose `compensationType` is `"Salary"`; period is the `interval` with `"1 "` removed and lower-cased (e.g. `"1 YEAR"` → `year`).
  - `description_html` ← `descriptionHtml`; `description_text` ← `descriptionPlain`, or derived from the HTML.
  - `apply_url` ← `applyUrl`; `source_url` ← `jobUrl`; `source_platform` = `"Ashby"`.
- **Left null:** closing date; experience unless `finalize_job` finds it.

## Gotchas and limits

- Unlisted jobs (`isListed: false`) are skipped, so they also count as "not seen" for closing purposes.
- Only the first salary component is used; equity or bonus components are ignored.
