# `backend/jobhunt/reports.py`

**Source:** [reports.py](../../../../backend/jobhunt/reports.py)
**In one sentence:** Writes two CSV files after each scrape run: the jobs that were new in that run, and a one-row-per-company coverage table.

## What it does

These reports are for people and spreadsheets, not for the API. At the end of a run, [scrape.py](scrape.md) `finish_run` calls both functions:

- `data/scrape/new_jobs/run_{id}.csv`: every job first seen in that run (found through `new_job_events`), sorted by company and title.
- `data/discovery/adapter_coverage.csv`: one row for **every** company (not just the ones in this run): which platform and adapter it has, its last scrape status, job count, error and note. It combines the database with the discovery results CSV.

## Where it fits

- **Called by:** [scrape.py](scrape.md) `finish_run`.
- **Depends on:** [adapters/registry.py](adapters/registry.md) `adapter_for`, [adapters/runner.py](adapters/runner.md) `company_ref`, [db.py](db.md), [models.py](models.md), [settings.py](settings.md).
- **DB tables read:** `jobs`, `new_job_events`, `companies`.
- **Files read:** `data/discovery/discovery_results.csv` (written by [discover.py](discover.md)), if present.
- **Files written:** the two CSVs above (overwritten each time).

## Functions and classes

### `COVERAGE_COLUMNS`
- Column order of the coverage CSV: `company_name, sector, discovery_status, detected_platform, adapter, status, jobs_returned, last_success_at, error, note, duration_s, checked_at`.

### `write_new_jobs_csv(run_id)`
- **What it does:** joins `jobs` with `new_job_events` for this run and writes columns `company_name, role_title, location_raw, posted_date, apply_url, source_url, files_dir`.
- **Side effects:** creates `data/scrape/new_jobs/` if needed, writes `run_{run_id}.csv`, logs the count.

### `write_coverage_csv()`
- **What it does:** for every company, sorted by name:
  - `discovery_status` from the discovery CSV;
  - `detected_platform` and `adapter` from the current `company_ref` + registry (so overrides apply);
  - `status`: the company's last scrape status if it has been scraped (`last_run_at` and `adapter_tag` both set); otherwise `NOT_RUN` if an adapter exists, else `NO_ADAPTER`;
  - `jobs_returned`: `last_job_count`, only when scraped and `OK`;
  - `error`: the last scrape error if scraped, else the discovery error;
  - `note`, `last_success_at`, `checked_at` (= `last_run_at`).
- **Side effects:** writes `data/discovery/adapter_coverage.csv`, logs the row count.

## Data in and out

- **DB read:** `jobs` joined with `new_job_events` (by `run_id`); all `companies`.
- **Files:** reads `data/discovery/discovery_results.csv`; writes `data/scrape/new_jobs/run_{id}.csv` and `data/discovery/adapter_coverage.csv`.
- No network.

## Gotchas and limits

- `duration_s` is always empty in the coverage CSV; durations live in `company_runs`.
- The coverage file reflects all companies' latest state, not only this run, so it is the same whichever run wrote it last.
- `status` can be a discovery status (for example `NEEDS_BROWSER`) when `last_run_at` and `adapter_tag` are set from an older scrape but discovery has since overwritten `companies.status`; this depends on what [discover.py](discover.md) writes.
