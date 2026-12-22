# `backend/jobhunt/live.py`

**Source:** [live.py](../../../../backend/jobhunt/live.py)
**In one sentence:** Lets the admin console watch a scrape as it happens: the scrape process writes a small JSON "snapshot" file every second, and the API reads it (or, for old runs, rebuilds what it can from the log).

## What it does

A scrape runs in its own process, separate from the API. To show progress, the scrape process keeps an in-memory description of the run (phase, companies running now with their current stage and request counts, companies finished with their results) and writes it every second to `data/scrape/live/run_{id}.json`. The write is *atomic*: it writes a temporary file and renames it over the old one, so a reader never sees half a file.

The API side reads that file. If the run claims to be running but the file has not been refreshed for 30 seconds, the snapshot is flagged `stale` (the process has probably gone).

Runs from before live snapshots existed, or whose snapshot is missing, can be partly reconstructed from `data/scrape/scrape.log`: each finished company left one log line. The log has nothing about companies that were in flight.

## Where it fits

- **Writer side:** [scrape.py](scrape.md) creates one `LiveProgress` per run, calls `phase`, `start`, `finish`, `stop`, and runs `run_flusher` as a background task. [crawl/progress.py](crawl/progress.md) updates the per-company entry (stage, requests, last URL) through a context variable that `start` sets.
- **Reader side:** [api/admin.py](api/admin.md) (`GET /scrape/live`, run detail), [run_history.py](run_history.md) (back-fill), [scrape.py](scrape.md) (on resume, to carry over already-finished companies).
- **Files:** writes `data/scrape/live/run_{id}.json` (and a `.tmp` sibling); reads it and `data/scrape/scrape.log`.
- No database access.

## Functions and classes

### Constants
- `RUNNING_PHASES = ("starting", "scraping", "saving")`: phases in which the run is considered in progress.
- `STALE_AFTER_S = 30`: a running snapshot older than this is `stale`.

### `_now()`, `live_dir()`, `snapshot_path(run_id)`
- Current UTC time as ISO text; `data/scrape/live/`; `data/scrape/live/run_{id}.json`.

### `class LiveProgress`
Owned by the scrape process. Its `state` dict holds: `run_id`, `pid`, `command` (the command line), `trigger`, `scope`, `concurrency`, `phase`, `phase_detail`, `started_at`, `updated_at`, `finished_at`, `total`, `running` (company → live entry), `done` (finished companies in finish order), `resumed`.

- `__init__(run_id, *, trigger, scope, concurrency, total, done=None)`: sets up the state; `done` carries over companies finished by an earlier process of the same run when resuming (and sets `resumed`). Creates the folder.
- `phase(name, detail=None)`: sets the phase and writes the file immediately.
- `start(company, adapter, platform) -> dict`: adds a live entry (`stage` "fetching job list", request and cache-hit counters, last URL/status/time, current activity) and makes it the current entry for [crawl/progress.py](crawl/progress.md) in this async task.
- `finish(row)`: moves the company from `running` to `done` with its status, job counts, error and note (each cut to 300 characters), duration, request count and finish time. Also copies the request count into the result row so it is saved in `company_runs`.
- `flush()`: writes the state atomically (temp file, then rename), pretty-printed (`indent=1`, non-ASCII characters kept as is) like the project's other JSON files, so it can be read by eye.
- `async run_flusher()`: flushes every second until `stop` is called.
- `stop(phase)`: sets the final phase (`done`, `interrupted` or `failed`) and `finished_at`, ends the flusher, and flushes.

### `read_snapshot(run_id) -> dict | None`
- **What it does:** reads the run's snapshot, adds `source: "live"` and `stale` (true only for a running phase not updated for 30 s).
- **Returns:** `None` if the file is missing or unreadable.

### `from_log(run_id, run_started_at, run_finished_at=None) -> dict | None`
- **What it does:** scans `scrape.log` for lines in the format `[i/N] <company, 34 chars> <adapter> <status> …` whose timestamp falls within the run's start/finish times, and builds a `done` list: company, adapter, status, and for `OK` lines jobs/new/closed parsed from "N jobs (+X new, -Y closed)"; for other lines the rest of the line becomes the error.
- **Returns:** `{run_id, source: "log", total, running: {}, done, started_at}`, or `None` if the log is missing or has no matching lines.
- **Notes:** log times are the machine's local time while run times are naive UTC; the function converts between them. Matching is by time window only, so lines from another process writing to the same log at the same time would be mixed in.

## Gotchas and limits

- The log parser depends on the exact log format in `scrape._scrape_all`; company names are padded/truncated to 34 characters there.
- When a run is resumed, `scrape.run` passes the earlier `done` entries minus the companies about to be redone, so a company is not listed twice.
