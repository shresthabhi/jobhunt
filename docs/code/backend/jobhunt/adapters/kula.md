# `backend/jobhunt/adapters/kula.py`

**Source:** [kula.py](../../../../../backend/jobhunt/adapters/kula.py)
**In one sentence:** Reads a company's Kula careers board from the data that the board's web page already contains, with a single page request.

## What it does

Kula is a recruiting platform (an ATS, applicant tracking system) whose boards live at `careers.kula.ai/{slug}`. Kula has a JSON API, but its `robots.txt` (the file where a site lists what automated clients may fetch) disallows `/api/`, so the adapter does not use it.

The board page is built with Next.js, a web framework. When the server sends the page, it embeds the data for the page in small script tags of the form `self.__next_f.push([1, "..."])`. Joined together, these form a "flight" stream (Next.js's own text format for sending page data). Somewhere in it is a JSON object starting `{"jobs":[` with every job, including descriptions. The adapter joins the script chunks, finds and decodes that object, and turns each job into a `RawJob`.

One extra step: long descriptions are not inline. The job's description field holds a reference like `"$23"`, and the actual HTML is in a separate stream row `23:T<length in hex>,<html>`. The adapter splits the stream into rows and swaps references for their text. It also reads the board's department tree so that a job can be given both a department (parent) and a team (leaf), and finds each job's public page link in the HTML.

## Where it fits

- Selected by [registry.py](registry.md) when `platform == "Kula"` and `board_token` (the slug) is set.
- Called by [scrape.py](../scrape.md), which also shows `last_note`; output finalised by `finalize_job` ([base.py](base.md)) and saved by [storage.py](../storage.md).
- Uses [crawl/polite.py](../crawl/polite.md).

## Functions and classes

### Constants
- `BASE = "https://careers.kula.ai"`; `_PUSH` (finds `self.__next_f.push([...])` script contents); `_ROW` (a row id in hex followed by `:`); `_REF` (a `$<hex>` reference).

### `_flight_text(html) -> str`
- Decodes every push array as JSON and concatenates their string payloads (the second element) into one stream. Chunks that are not valid JSON are skipped.

### `_flight_rows(stream) -> dict[str, str]`
- Splits the stream into rows keyed by hex id. A row whose content starts with `T` is a text row: the hex number after `T` is its length in UTF-8 bytes, and exactly that many bytes after the comma are its text. Other rows end at the next newline. Unrecognised text is skipped to the next newline.

### `_resolve(value, rows)`
- If `value` is `$<hex>` and that row exists, returns the row text. `$$...` means a literal string starting with `$`. Other `$` sentinels (e.g. `$undefined`) give `None`. Non-strings and strings not starting with `$` are returned unchanged.

### `KulaAdapter`
- `name = "kula"`.
- **`__init__()`:** `last_note = None`.
- **`can_handle(company)`:** platform `"Kula"` and a `board_token`.
- **`async fetch_jobs(company, client) -> list[RawJob]`:**
  - GET `https://careers.kula.ai/{slug}` as HTML; non-200 raises `AdapterError`.
  - Build the stream; if `{"jobs":[` is not found raises `AdapterError("no jobs payload ...")`; if that JSON cannot be decoded raises `AdapterError("unparseable jobs payload ...")`.
  - Build the rows map and a map of job id → public URL from links `href="/{slug}/{id}-{title-slug}"` in the HTML.
  - Skip jobs with `listed: false` or `on_career_page: false`.
  - For each kept job: resolve `ats_job.job_description`; walk the department tree from the job's `ats_department.id` up through `parent_id` links (guarding against loops) to build `department_path` (root → leaf).
  - `source_url` = the matched public URL, or `https://careers.kula.ai/{slug}/{id}`.
  - Sets `last_note` to "N jobs on {url} (no server-side country filter)".
- **`normalize(raw, company) -> Job`:** see mapping below.

## Data in and out

- **Page:** `GET https://careers.kula.ai/{board_token}` (one request in total).
- **Field mapping:**
  - `job_id` ← `id`; `role_title` ← `title`.
  - Department / team: if the department path has two or more levels, `department` = parent of the leaf and `team` = leaf (the code notes the job page shows the parent); with one level, `department` = that name and `team` empty; with none, `department` = `ats_department.name`.
  - `posted_date` / raw ← `launch_at` (the module notes the job page's JSON-LD uses this value as `datePosted`); `closing_date` / raw ← `end_at`.
  - Location: each office as `location` (or `name`), with " (Remote)" appended when `remote` is true, de-duplicated and joined with "; ", then parsed; workplace ← `ats_job.workplace`. If the first office has a `location`, its structured `city`, `state`, `country` override the parsed values.
  - `employment_type` ← `ats_job.work_type_name`, else `ats_job.employment_type`.
  - `description_html` ← resolved `ats_job.job_description` (if a string); text derived.
  - `apply_url` and `source_url` ← job page URL; `source_platform` = `"Kula"`.
- **Left null:** salary; experience unless `finalize_job` finds it.

## Gotchas and limits

- Depends on Next.js's internal flight format, which is not a public API and may change.
- No country filter is applied: every job on the board is kept, wherever it is.
- If a description reference cannot be resolved, the description is empty for that job.
