# `backend/jobhunt/adapters/smartrecruiters.py`

**Source:** [smartrecruiters.py](../../../../../backend/jobhunt/adapters/smartrecruiters.py)
**In one sentence:** Reads SmartRecruiters public careers pages and checks their pagination against the published counts.

## What it does

The adapter opens `careers.smartrecruiters.com/{company}` and follows the same-site HTML requests declared by its pagination controls. Some boards use location pages and a separate Show more control for longer location lists. Others provide a flat job list that ends with an empty page. The separate host `api.smartrecruiters.com` is excluded by its robots.txt.

The adapter records the advertised total for grouped boards and verifies the number of unique requisitions in each location. A missing page, count mismatch, or unreadable job detail keeps the result partial so storage preserves unseen jobs.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "SmartRecruiters"` and `board_token` is set.
- Called by [scrape.py](../scrape.md), which reads `partial` and `last_note`; output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses `job_posting` and `posting_location` from [schema_org.py](schema_org.md) and the polite client from [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### `SmartRecruitersAdapter`
- `name = "smartrecruiters"`.
- **`__init__()`:** initializes `last_note` and `partial` for the run.
- **`can_handle(company)`:** platform `"SmartRecruiters"` and a `board_token`.
- **`async _listing(company, client)`:** follows the public list and group pages, deduplicates by requisition ID, and records the count and coverage in `last_note`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - Read the listing and fetch structured `JobPosting` data from each detail page.
  - Defer detail requests after a throttling response and mark the run partial.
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

- Location totals count a requisition in each location where the board lists it. The scraper checks each location and saves a single record per requisition.
- Flat boards may publish no count. The adapter then verifies the empty response after the last page.
