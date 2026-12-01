# `backend/jobhunt/manual_import.py`

**Source:** [manual_import.py](../../../../backend/jobhunt/manual_import.py)
**In one sentence:** Imports a Darwinbox company's jobs from files the user saved in their own web browser, for sites that block this tool.

## What it does

Darwinbox (an ATS: applicant tracking system, the software companies use to post jobs) answers this tool's requests with a Cloudflare 403 ("forbidden"). When the careers page opens normally in the user's own browser (signed out, with no captcha solved on the user's behalf), the user can save what their browser received and run:

```
uv run python -m jobhunt.manual_import --company "Tata 1mg" ~/Downloads/1mg.har [more files]
make import COMPANY="Tata 1mg" FILES=~/Downloads/1mg.har
```

**Nothing is fetched from the network.** The command only reads the saved files.

Accepted files:
- A **HAR** export (the browser's Network tab, "Save all as HAR": a JSON record of every request and response). Only response bodies for `/ms/candidateapi/job/alljobs` (list pages) and `/ms/candidateapi/job/{id}` (job details) on the company's own Darwinbox host are used. Request headers and cookies are ignored, and the HAR is not copied anywhere.
- A single saved **JSON response**: a list page (`{"data": [...]}`) or a job detail (`{"message": {"job": {...}}}`).

The jobs are normalised by the regular Darwinbox adapter, so the field rules are the same as a live scrape (missing values stay null). Each job's `source_platform` is set to "Darwinbox (manual import)". They are saved with [storage.py](storage.md) like any scrape, under a `scrape_runs` row with `kind = "import"`.

**Closing:** jobs absent from the import are only marked closed when the capture provably holds the whole list: list pages 1..n are all present, and page n has fewer items than the page size the request asked for. Otherwise the import counts as partial and nothing is closed.

The company's `status`/`error` stay what the live scrape found (for example `BLOCKED`): the import adds jobs, it does not make the site scrapable. The import summary goes into `companies.last_note`, and the capture date goes into the note and the run's scope.

## Where it fits

- **Run by:** a person (`make import …`).
- **Depends on:** [adapters/darwinbox.py](adapters/darwinbox.md) (`DarwinboxAdapter`, `_company_id`), [adapters/base.py](adapters/base.md) (`CompanyRef`, `RawJob`, `finalize_job`), [adapters/runner.py](adapters/runner.md) `company_ref`, [storage.py](storage.md) `persist_company`, [db.py](db.md), [models.py](models.md), [util.py](util.md).
- **DB tables:** `companies` (read; `last_note` write), `scrape_runs` (insert/update), `run_errors` (on failure), plus everything `persist_company` writes (`jobs`, `new_job_events`, `companies.last_job_count`).
- **Files:** reads the given HAR/JSON files; writes per-job folders under `data/jobs/` via storage.

## Functions and classes

### Constants
- `LABEL = "Darwinbox (manual import)"`: fixed text, so a re-import does not change every job's content hash.
- `_LIST_RX`, `_DETAIL_RX`: URL path patterns for list and detail responses.

### `class ImportError_(Exception)`
- A user-facing import error (named with an underscore to avoid hiding Python's built-in `ImportError`).

### `class Capture`
- Everything gathered from the files: `pages` (page number → items), `page_limits` (page number → page size the request asked for), `unnumbered` (list items whose page is unknown, e.g. bare JSON files), `details` (job id → detail), `captured` (capture dates), `date_source` ("HAR request time" / "file modified"), `skipped_other_host` (count), `files` (names used).
- `items()`: all list items in page order, then unnumbered ones, de-duplicated by `id`.
- `complete()`: true only if there are no unnumbered items, pages 1..n are all present, page n's requested limit is known, and page n is short.

### `_body_text(content) -> str | None`
- The response body text from a HAR entry, decoding base64 if needed.

### `_add_list(cap, payload, post_data) -> bool`
- If the payload has a `data` list, stores it. The page number and limit come from the JSON request body (`postData`); if there is no page number the items go to `unnumbered`.

### `_add_detail(cap, payload) -> bool`
- If the payload has `message.job` with an `id`, stores it as a detail.

### `read_har(path, host, cap)`
- Goes through HAR entries: keeps only list/detail URLs, only on `host` (others are counted as skipped), only HTTP 200 with a body that parses as JSON. Each used entry's `startedDateTime` is recorded as a capture date.

### `read_json(path, cap)`
- Reads one saved response; uses the file's modification date as the capture date.

### `load_capture(paths, ref) -> Capture`
- Reads each file as HAR (if it has a `log` object) or bare JSON. The host is the company's Darwinbox board token. Raises `ImportError_` for unreadable files or if no job list was found (mentioning how many responses were for other hosts).

### `build_jobs(cap, ref) -> (raws, jobs)`
- For each list item builds a `RawJob` (listing + detail if captured, source URL `https://{host}/ms/candidatev2/{company id}/careers/jobDetails/{job id}`), normalises it with the Darwinbox adapter, sets `source_platform = LABEL`, and applies `finalize_job`.

### `run(company_name, paths) -> dict`
- **What it does:**
  1. Finds the company by exact name; refuses if it is not a Darwinbox company with a board token.
  2. Creates a `scrape_runs` row (`kind="import"`, `trigger="cli"`, scope = company).
  3. Loads the capture, builds jobs, decides `complete`, calls `persist_company`.
  4. On any error: marks the run `failed` (1 attempted, 1 failed), adds a `run_errors` row, re-raises.
  5. On success: fills run counters, status `done`, scope `"<company> (captured <date>)"`, and sets `companies.last_note` to a summary (job count, files, capture date and how it was found, pages, detail count, and whether missing jobs were closed).
- **Returns:** `{run_id, note, new, updated, unchanged, closed, complete}`.

### `main()`
- Parses `--company` and file paths, runs the import, prints the note and counts. An `ImportError_` is printed and the program exits with code 1.

## Data in and out

- **Input:** HAR files or saved JSON bodies from the user's own browser.
- **Field mapping:** identical to the live Darwinbox adapter; only `source_platform` is overridden.
- **Output:** `jobs` rows and job folders (via storage), one `scrape_runs` row, `companies.last_note`.

## Gotchas and limits

- The import run's `scrape_runs` row is created with the default status `running` and has no `pid`/`host`. It is a `kind="import"` run, so [checkpoint.py](checkpoint.md) never treats it as orphaned; if the process is killed mid-import, that row stays `running`.
- Item ids are compared as given; a list item without an `id` is dropped by `items()`.
- Only Darwinbox is supported.
