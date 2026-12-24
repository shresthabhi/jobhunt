# `backend/jobhunt/storage.py`

**Source:** [storage.py](../../../../backend/jobhunt/storage.py)
**In one sentence:** Saves one company's freshly scraped jobs: adds new ones, updates edited ones, marks vanished ones as closed (only when it is safe to), writes a folder of files per job, and stamps `updated_at` so downstream services can sync only what changed.

## What it does

After an adapter has fetched and normalised a company's postings, [scrape.py](scrape.md) hands the whole list to `persist_company`. This function compares the list with what the database already holds for that company and performs an *upsert* (insert if new, update if it exists), keyed on the pair (company name, job id).

For each job it decides whether the job is **new**, **updated** (its content changed), **unchanged**, or **reactivated** (it had been closed and is back). It copies the normalised fields onto the `jobs` row, records a `new_job_events` row for new jobs, and writes the job's files under `data/jobs/{company_slug}/{job_dir}/`.

Jobs that were active before but are missing from this fetch are probably closed. But a missing job can also mean the fetch went wrong, so closing has safety rules (below). Finally, every job whose downstream-visible state changed gets the same `updated_at` timestamp, written at the very end of the transaction so the change feed ([api/feed.py](api/feed.md)) sees changes in commit order.

### Folder layout (relative to the data directory, normally `data/`)

```
jobs/{company_slug}/{job_dir}/job.json            all normalised fields + tracking timestamps
                              description.txt     plain text (only if there is one)
                              description.html    original HTML (only if there is one)
                              raw_response.json   unmodified source record(s): {"listing", "detail"}
                              page.html           rendered/fetched page (HTML-scraped jobs)
                              (attachments live in data/attachments/, linked from job.json)
```

### The closing rule

A job missing from this run is marked `is_active = False` only when **all** of these hold:
1. the fetch succeeded (if it failed, `persist_company` is never called);
2. the fetch was **complete**: the adapter did not flag its result as `partial` (for manual imports: the capture provably holds the full list);
3. it did not **collapse**: if the company had at least 10 active jobs (`COLLAPSE_MIN_ACTIVE`), this fetch must have found at least 50% of that number (`COLLAPSE_RATIO`). A sudden drop is more likely a broken fetch than mass closures.

If a rule blocks closing, nothing is closed, a warning is logged, and the reason is returned in `closing_skipped` (scrape.py appends it to the company's note).

### When `updated_at` moves

`updated_at` is set when a job is **created**, its **content changes**, it is **closed**, or it is **reopened**. It is *not* set when a job is merely seen again. `GET /feed/jobs` pages through jobs ordered by `(updated_at, id)`, so a downstream service (for example resume matching) can fetch only the changes since its last sync.

## Where it fits

- **Called by:** [scrape.py](scrape.md) `run_company` (in a worker thread, under its persist lock) and [manual_import.py](manual_import.md) `run`. `job_folder` is also used by scrape.py for attachment downloads.
- **Depends on:** [adapters/base.py](adapters/base.md) (`CompanyRef`, `Job`, `RawJob`), [db.py](db.md), [models.py](models.md), [settings.py](settings.md) (`data_dir`), [util.py](util.md).
- **Read by others:** [api/feed.py](api/feed.md) relies on `updated_at`; [api/jobs.py](api/jobs.md) serves files from `files_dir`; [reports.py](reports.md) reads `new_job_events`.
- **DB tables:** `jobs` (read, insert, update), `new_job_events` (insert), `companies.last_job_count` (update).
- **Files:** the folder layout above.

## Functions and classes

### Constants
- `SOURCE_FIELDS`: the normalised fields copied from the `Job` onto the database row each run: title, department, team, posted/closing dates (parsed and raw), location parts, workplace type, employment type, experience (raw, min, max), salary (raw, min, max, currency, period), description text/HTML, apply URL, source platform, source URL.
- `KEEP_IF_MISSING = {description_text, description_html, posted_date, closing_date, closing_date_raw}`: fields that usually come from a per-job *detail* request, which an adapter may skip in some runs (rate limits, incremental mode). For an existing job, an empty value here never replaces one already stored.
- `COLLAPSE_RATIO = 0.5`, `COLLAPSE_MIN_ACTIVE = 10`: the collapse guard of the closing rule.

### `job_dir_name(job_id) -> str`
- **What it does:** turns a job id into a safe folder name. Characters other than letters, digits, `.`, `_`, `-` become `_`; leading/trailing dots and underscores are removed; the result is cut to 80 characters.
- **Notes:** if anything had to change (or the result is empty), a short hash of the original id is appended (`-` + first 8 hex characters of SHA-1). That keeps two different ids that clean up to the same text from sharing a folder.

### `job_folder(company_slug, job_id) -> Path`
- `data_dir / "jobs" / company_slug / job_dir_name(job_id)`.

### `content_hash(job) -> str`
- **What it does:** SHA-256 of the job's normalised fields as sorted JSON, excluding `attachments`.
- **Notes:** stored in `jobs.content_hash`; a different hash next run means the posting was edited.

### `class PersistResult`
- A small record of what happened: counts `new`, `updated`, `unchanged`, `reactivated`, `closed`, `duplicates` (same job id twice in one fetch), the `closing_skipped` reason (or `None`), and `new_ids` (job ids that were new).

### `_write_files(folder, job, raw, row)`
- **What it does:** writes the job's folder.
  - `job.json`: the normalised job plus `db_id`, `first_seen_at`, `last_seen_at`, `is_active` and `attachments` from the row.
  - `description.txt` / `description.html`: written from the **row** values (which may be an earlier, kept description). If the value is empty and an old file exists, the old file is deleted so no stale copy is left.
  - `raw_response.json`: `{"listing": …, "detail": …}` from the source, unchanged.
  - `page.html`: only if the raw job has page HTML.
- **Side effects:** files on disk.

### `_touch_job_json(data_dir, row)`
- **What it does:** for a job seen again without detail data, updates only `last_seen_at` and `is_active = true` in its existing `job.json` and removes any `closed_detected_at`. Does nothing if the file does not exist.

### `persist_company(company_id, ref, jobs, raws, run_id, complete, attachments=None) -> PersistResult`
- **What it does:** the main upsert, in one database transaction:
  1. Load every existing `jobs` row with `company_name == ref.name`; count how many were active.
  2. For each `(job, raw)` pair:
     - A job id already seen in this batch → counted as a duplicate and skipped.
     - **New** → insert a row (`first_seen_at = last_seen_at = now`, active), count it, remember its id.
     - **Existing but inactive** → count as reactivated (and mark for `updated_at`).
     - **Listing only** (`raw.listing_only`) → mark the job seen and active, update its tracking fields in `job.json`, and preserve its stored details. If the listing supplies a previously missing posting date, save it and count the job as updated.
     - **Existing** → compare hashes: different = updated (mark for `updated_at`), same = unchanged. Set `last_seen_at = now`, active.
     - Copy `SOURCE_FIELDS` onto the row, except empty `KEEP_IF_MISSING` fields on existing rows. Store `content_hash`, the attachment list (if this run downloaded any), and `files_dir`.
     - Flush (to get the new row's id), add a `NewJobEvent` for new jobs, write the files.
  3. Apply the closing rule to active jobs not seen this time. Closed jobs get `is_active = False` and their `job.json` gets `is_active: false` and `closed_detected_at`.
  4. Set `companies.last_job_count` to the number of distinct jobs seen.
  5. Flush, take one timestamp, set it as `updated_at` on every marked row, commit.
- **Inputs:** company id, its `CompanyRef` (name and slug), normalised jobs and their raw records (same length and order), the run id (for `new_job_events`), `complete` (False when the adapter or import says the list may be partial), and optional `{job_id: attachment entries}`.
- **Returns:** a `PersistResult`.
- **Side effects:** DB writes, files, a warning log line when closing is skipped.
- **Notes:** the final flush happens before the timestamp is taken. In SQLite the first write in a transaction takes the database's write lock, so no other writer can commit between "take timestamp" and "commit". That keeps the feed's `(updated_at, id)` order the same as commit order, so a consumer paging by cursor never misses a change.

## Data in and out

- **In:** normalised `Job` objects and `RawJob` source records from an adapter (or the manual import).
- **DB:** `jobs` (all `SOURCE_FIELDS`, `content_hash`, `attachments`, `files_dir`, `first_seen_at`, `last_seen_at`, `is_active`, `updated_at`), `new_job_events`, `companies.last_job_count`.
- **Files:** `job.json`, `description.txt`, `description.html`, `raw_response.json`, `page.html` per job; `job.json` edits for seen-again and closed jobs.
- **No network.**

## Edits and job history

Every job has a history in `job_events`, one row per event, only ever added:

| `kind` | When | `changes` |
|---|---|---|
| `opened` | first stored | none |
| `edited` | an open job's posting changed | `{field: [before, after]}`; descriptions by length only |
| `closed` | missing from a complete fetch | none |
| `reopened` | listed again after closing | the new posting date, if it moved |

`jobs.edited_date` is the day of the last edit, shown to candidates as "Updated". It differs from `updated_at`, which drives the feed and also moves on closing, reopening and changes on our side. Reopening clears it.

- `_edits` compares the title, department, location, employment type, experience, salary, closing date and description, ignoring whitespace and location order. It compares nothing when the job was last read from a different source, and a field missing on either side is not an edit.
- `_source_edit` handles a source that gives its own edit date (`Job.source_updated_date`, only Accenture). The open job keeps its earliest `posted_date`.
- Listing-only jobs (detail page skipped) are never compared, so edits on those sources are not detected.
- `edited` rows start 2026-12-24. Jobs stored before then have no `opened` row; use `first_seen_at`.

## Gotchas and limits

- Jobs are matched by **company name** plus job id, not company id. Renaming a company in the database would make its old jobs look like a different company's.
- The `content_hash` is computed from the freshly fetched job. If an adapter skips the detail request without marking the job `listing_only`, the fetched job lacks its description, so its hash differs from the stored one: the job counts as "updated" and its `updated_at` moves even though the kept description did not change.
- Closing is all or nothing per company: if the collapse guard trips, none of the missing jobs are closed that run.
- A listing-only job that had been closed is reactivated and stamped. It takes the listing's posting date when that is newer than the stored one; its other stored fields are not refreshed until a run fetches its detail.
- Folder names are derived from the job id. If a source changes a posting's id, the old folder stays (the old job is closed) and a new folder is created.
