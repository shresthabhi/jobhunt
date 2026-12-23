# `backend/jobhunt/scrape.py`

**Source:** [scrape.py](../../../../backend/jobhunt/scrape.py)
**In one sentence:** The command-line program that runs one "scrape run": for every chosen company it picks the right adapter, fetches and cleans that company's job postings, saves them, and records the result, so a run can be resumed if it stops part-way.

## What it does

A *scrape run* is one pass over a list of companies. For each company the program asks the adapter registry which *adapter* (a small module that knows how to read one job platform, such as Greenhouse or Workday) can handle it. The adapter downloads the job list from the company's ATS (applicant tracking system: the software companies use to post jobs). Each posting is then *normalised* (turned into the same `Job` shape whatever the source), linked job-description files are downloaded, and everything is written to the database and to a per-job folder on disk by [storage.py](storage.md).

Several companies run at the same time (8 by default). This is *async* code: one Python process juggles many network waits at once instead of using many threads. All network traffic goes through one shared `PoliteClient` ([crawl/polite.py](crawl/polite.md)), which obeys robots.txt, spaces out requests per website and caches responses on disk.

As soon as a company finishes, its result is *checkpointed* (committed to the database as "done for this run") by [checkpoint.py](checkpoint.md). If the process stops or crashes, a later `--resume RUN_ID` re-runs only the companies that have no checkpoint yet. When every company is done the run is closed, missing history rows are back-filled, and two CSV reports are written ([reports.py](reports.md)).

Each company ends with one of four coverage statuses: `OK` (the adapter ran; 0 jobs is a valid answer), `BLOCKED` (robots.txt forbids it, or bot protection / HTTP 403), `FAILED` (any other error, with the reason) or `NO_ADAPTER` (no adapter can handle this company; nothing was attempted).

## Where it fits

- **Started by:** a person (`make scrape`, `make resume RUN=…`, or `uv run python -m jobhunt.scrape …`), or by the API as a child process via [api/launcher.py](api/launcher.md) (manual "Scrape" button, the daytime queue in [api/scheduler.py](api/scheduler.md), and automatic resume of dead runs).
- **Run lifecycle and checkpoints:** [checkpoint.py](checkpoint.md) (`create_run`, `claim`, `heartbeat`, `record_company`, `finish`).
- **Choosing an adapter:** [adapters/runner.py](adapters/runner.md) `company_ref` (company row + overrides → `CompanyRef`) and [adapters/registry.py](adapters/registry.md) `adapter_for`.
- **Shared post-processing:** [adapters/base.py](adapters/base.md) `finalize_job`.
- **HTTP:** [crawl/polite.py](crawl/polite.md) `PoliteClient`, `RobotsDisallowed`.
- **Live progress:** [live.py](live.md) `LiveProgress` (JSON snapshot every second) and [crawl/progress.py](crawl/progress.md) (per-company stage text).
- **Saving jobs:** [storage.py](storage.md) `persist_company`, `job_folder`.
- **Time limits:** [planner.py](planner.md) `timeout_for`.
- **Batches:** [batching.py](batching.md) for `--batch I/N`.
- **After the run:** [run_history.py](run_history.md) `backfill`, [reports.py](reports.md).
- **DB tables:** reads `companies`, `company_runs`, `jobs`; writes (through the modules above) `scrape_runs`, `company_runs`, `run_errors`, `jobs`, `new_job_events`, `companies`. See [models.py](models.md).
- **Files:** appends to `data/scrape/scrape.log`; writes `data/scrape/live/run_{id}.json`, `data/jobs/…`, attachment files, and the CSV reports.

## Functions and classes

### Constants
- Status `DEFERRED`: the company's host answered only bot checks this run, so it was not contacted. Nothing is recorded; it keeps its last status and stays due.
- The per-company limit (3x the usual time) doubles for each run in a row that hit it (`timeouts_in_a_row`).
- `COMPANY_TIMEOUT_S = 3 * 3600` (3 hours): the hard ceiling for one company. Large Workday boards, at about 3 seconds per request, can take a long time.
- `TIMEOUT_FLOOR_S = 600` (10 minutes): the smallest per-company limit. The real limit is 3× the company's typical duration, kept between floor and ceiling (see `planner.timeout_for`).
- `INCREMENTAL_ADAPTERS = {"workday"}`: adapters that are given "incremental hints" so they can skip detail requests for jobs already stored.
- `_PERSIST_LOCK`: an `asyncio.Lock`. SQLite allows one writer at a time, so saving a company's jobs and writing its checkpoint are done one company at a time inside this process.

### `_classify(exc) -> (status, message)`
- **What it does:** turns an exception into a coverage status.
- **Inputs:** the exception raised while scraping a company. **Returns:** `("BLOCKED", …)` for `RobotsDisallowed` or when the message contains "cloudflare", "bot protection", "captcha" or "http 403"; otherwise `("FAILED", "<ExceptionType>: <message>")`.
- **Side effects:** none.

### `async _download_attachments(client, ref, jobs, raws) -> dict[job_id, list[dict]]`
- **What it does:** for every posting whose raw data lists attachment URLs (for example a PDF job description), links each file through `attachments.fetch()`: one copy per distinct file in `data/attachments/`, and a URL already fetched recently is not downloaded again.
- **Returns:** `{job_id: [{"url", "name", "file", "sha256", "size"} or {"url", "file": None, "error"}]}`. `file` is relative to the data directory.
- **Side effects:** network downloads (through `PoliteClient.download`), files on disk.
- **Notes:** a failed download is recorded with its error (cut to 300 characters) and never fails the job.

### `typical_durations() -> dict[company_id, float]`
- **What it does:** for each company, the median duration of its last 5 successful (`OK`) runs that recorded a duration.
- **Side effects:** reads `company_runs`.
- **Notes:** used to give each company its own time limit.

### `_incremental_hints(c, run_id) -> dict`
- **What it does:** builds the hints given to incremental adapters (Workday): `last_success_at` = the latest `finished_at` of an `OK` `company_runs` row for this company from an earlier run, and `known_ids` = job ids of this company that already have a stored `description_text`.
- **Side effects:** reads `company_runs` and `jobs`.
- **Notes:** the adapter uses these to fetch details only for new or recent jobs; jobs it skips come back as `listing_only` and storage leaves their stored fields alone.

### `async run_company(client, c, run_id, live=None, timeout_s=COMPANY_TIMEOUT_S) -> dict`
- **What it does:** scrapes one company end to end and returns a result row (a plain dict).
  1. Builds the `CompanyRef` and picks the adapter. For Workday it adds the incremental hints.
  2. Registers the company with the live progress view.
  3. If there is no adapter, returns `status="NO_ADAPTER"` with the company's stored discovery error.
  4. Creates a fresh adapter instance (so notes from one company never leak into another).
  5. Calls `adapter.fetch_jobs` under `asyncio.wait_for(…, timeout_s)`. A timeout becomes a `TimeoutError` saying "stopped after N min (limit: 3x this company's usual time)".
  6. Normalises every raw posting and applies `finalize_job`.
  7. Downloads attachments.
  8. Waits for `_PERSIST_LOCK`, then runs `storage.persist_company` in a worker thread (so the database write doesn't block other companies' network work). `complete` is passed as `not adapter.partial`: an adapter that knows its list is incomplete prevents job closing.
- **Inputs:** shared `PoliteClient`, the `Company` row, the run id, the optional `LiveProgress`, the time limit in seconds.
- **Returns:** a dict with `company_name`, `company_id`, `sector`, `detected_platform`, `adapter`, `checked_at` (ISO time when the attempt started), `status`, `jobs_returned`, `error`, `note`, `duration_s`; for `OK` also `last_success_at`, `new`, `updated`, `unchanged`, `closed`, `reactivated`, `closing_skipped`.
- **Side effects:** network, files, `jobs`/`new_job_events`/`companies.last_job_count` writes (via storage), log lines, live progress updates.
- **Notes:** every exception is caught and recorded (status from `_classify`, error cut to 1000 characters). `jobs_returned` excludes duplicate job ids. If storage skipped closing jobs, the reason is appended to the adapter's note. `NO_ADAPTER` rows have no `duration_s` or `note`.

### `_scope(args) -> str | None`
- **What it does:** the label stored on the run (`scrape_runs.scope`): the `--scope` value if given; else `"batch I/N"` for `--batch`; else the comma-joined `--company` (or `--adapter`) values; else `None` meaning "all companies".

### `select_companies(args) -> list[Company]`
- **What it does:** chooses the companies for a new run, sorted by name.
  - `--company X --exact`: names must match exactly.
  - `--company X` without `--exact`: case-insensitive substring match.
  - `--adapter TAG`: keeps only companies whose chosen adapter has that name.
  - `--batch I/N`: keeps only batch I of N (see [batching.py](batching.md)).
- **Side effects:** reads `companies`.

### `async run(args) -> list[dict]`
- **What it does:** the top-level run. Either:
  - **Resume** (`--resume ID`): `checkpoint.claim(ID)` takes the run over and returns the companies still to do. The run's stored `options` (concurrency, cache TTL) and its `trigger`/`scope` replace the command-line values. Companies finished by the earlier process are read from the old live snapshot so the progress view shows them as done.
  - **New run:** `select_companies`, then `checkpoint.create_run` stores the planned company ids and options.
- Then calls `_run`. If the process is stopped (`KeyboardInterrupt`, `SystemExit`, or `asyncio.CancelledError`) the run is closed as `interrupted`; any other error closes it as `failed`. The exception is then re-raised.
- **Side effects:** `scrape_runs` and `run_errors` rows.
- **Notes:** `checkpoint.finish` only changes a run that is still `running`, so a run already closed as `done`, or cancelled by a person, is not overwritten.

### `async _heartbeat(run_id)`
- **What it does:** every `checkpoint.HEARTBEAT_EVERY_S` (30 s) writes `scrape_runs.heartbeat_at = now` in a worker thread. Errors are logged and ignored: a missed beat must not stop the scrape.

### `async _run(args, companies, run_id, total, previous_done) -> list[dict]`
- **What it does:** wraps the actual scraping with the live-progress writer and the heartbeat task. After `_scrape_all` it switches the live phase to "saving" and calls `finish_run` in a thread. On success the live snapshot ends in phase `done`; on a stop (Ctrl-C / SIGTERM / cancellation) it ends in phase `interrupted`, matching the database; on any other exception in phase `failed`. The heartbeat task is always cancelled.

### `async _scrape_all(args, companies, run_id, live_progress) -> list[dict]`
- **What it does:** runs `run_company` for all companies with at most `args.concurrency` at once (an `asyncio.Semaphore`). For each company: compute its time limit, scrape it, mark it finished in the live view, then (inside `_PERSIST_LOCK`) checkpoint it with `checkpoint.record_company`, and log one line `[i/N] company adapter status jobs (+new, -closed) error`.
- If anything goes wrong (including a stop), all other company tasks are cancelled and awaited before the exception continues upward.
- At the end it shuts down the shared Playwright browser (`adapters.generic_browser.shutdown_browser`).
- **Side effects:** everything `run_company` and `record_company` do; `scrape.log` lines.
- **Notes:** the log line format is parsed later by [live.py](live.md) `from_log` for old runs, so changing it would break that reader.

### `finish_run(run_id) -> None`
- **What it does:** marks the run `done`, logs its totals, back-fills `company_runs` for any older runs that lack them (failures are logged, never fail this run), and writes `new_jobs/run_{id}.csv` and `adapter_coverage.csv`.

### `main()`
- **What it does:** command-line entry point. Options: `--company` (repeatable), `--adapter` (repeatable), `--concurrency` (default 8), `--cache-ttl` (HTTP cache seconds, default 3600), `--trigger` (default `cli`), `--exact`, `--scope`, `--batch I/N`, `--resume RUN_ID`.
- Sets up logging to the console and to `data/scrape/scrape.log` (httpx logs quietened to warnings), and installs a SIGTERM handler that calls `sys.exit(143)` so a "please stop" signal unwinds normally and the run is marked `interrupted` (resumable) instead of dying silently.

## Data in and out

- **Command line in:** the options listed under `main()`.
- **Network:** whatever the adapters call, always through `PoliteClient`; attachment downloads.
- **DB read:** `companies` (selection, adapter choice), `company_runs` (typical durations, incremental hints), `jobs` (known ids with descriptions).
- **DB write:** see [checkpoint.py](checkpoint.md) and [storage.py](storage.md).
- **Files written:** `data/scrape/scrape.log`, `data/scrape/live/run_{id}.json`, `data/jobs/{slug}/{job_dir}/…`, `data/scrape/new_jobs/run_{id}.csv`, `data/discovery/adapter_coverage.csv`.

## Gotchas and limits

- Only one company saves to the database at a time per process (`_PERSIST_LOCK`). Two scrape processes (the scheduler's fast and slow lanes) can still write at the same time; SQLite's `busy_timeout` in [db.py](db.md) makes one wait for the other.
- A company that is in flight when the process dies is simply scraped again on resume. Its jobs upsert onto the same rows, so nothing is duplicated.
- `NO_ADAPTER` companies are not checkpointed (see [checkpoint.py](checkpoint.md)), so on resume they are "attempted" again; this costs nothing because no network call is made.
- Per-company time limits come from history. A company with no successful run gets the 3-hour ceiling.
- Jobs are only marked closed when the fetch was complete; see the closing rule in [storage.py](storage.md).
