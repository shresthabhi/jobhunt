# `backend/jobhunt/adapters/gem.py`

**Source:** [gem.py](../../../../../backend/jobhunt/adapters/gem.py)
**In one sentence:** Reads all job posts from a company's Gem job board with one request to Gem's public job-board API.

## What it does

Gem is a recruiting platform (an ATS, applicant tracking system) with public job boards. Its public API returns every post on a board, with full content, as one JSON list. The adapter makes that request, checks the response is a list, and converts each post into the shared `Job` format.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Gem"` and `board_token` is set.
- Called by [scrape.py](../scrape.md); output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### `GemAdapter`
- `name = "gem"`.
- **`can_handle(company)`:** platform `"Gem"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:** one GET. Non-200, or a response that is not a JSON list, raises `AdapterError`. `source_id` = `id`, `source_url` = `absolute_url`.
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Endpoint:** `GET https://api.gem.com/job_board/v0/{board_token}/job_posts/` → JSON array. No paging.
- **Field mapping:**
  - `job_id` ← `id`; `role_title` ← `title`.
  - `department` ← all `departments[].name` joined with ", ".
  - `posted_date` / raw ← `first_published_at` (the code notes `created_at` is draft creation and is not used).
  - Location ← `location.name`, or the office names (`offices[].location.name` or `offices[].name`) joined with "; ". When there is more than one office, `location_raw` is the joined office list. Workplace ← `location_type`.
  - `employment_type` ← `employment_type`.
  - `description_html` ← `content`; `description_text` ← `content_plain`, or derived from the HTML.
  - `apply_url` and `source_url` ← `absolute_url`; `source_platform` = `"Gem"`.
- **Left null:** team, closing date, salary; experience unless `finalize_job` finds it.

## Gotchas and limits

- When a post has both a `location.name` and several offices, city/state/country are parsed from `location.name`, but `location_raw` shows the office list.
