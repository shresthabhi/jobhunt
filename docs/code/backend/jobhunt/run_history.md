# `backend/jobhunt/run_history.py`

**Source:** [run_history.py](../../../../backend/jobhunt/run_history.py)
**In one sentence:** Builds the per-company history rows (`company_runs`) from a run's results, and back-fills them for older runs that finished without them.

## What it does

The `company_runs` table holds one row per company per scrape run. It powers the scrape-health page, the planner's statistics, per-company time limits, and resume checkpoints.

For current runs, [checkpoint.py](checkpoint.md) `record_company` writes each row as a company finishes, using `rows_from_results` from this module.

Runs from before that code existed (or whose process was started before it) have no rows. `backfill` fills them from the best available source, in order:
1. the live snapshot `data/scrape/live/run_{id}.json`: status, jobs, duration, requests;
2. `data/scrape/scrape.log`: status and job counts only; duration stays NULL.

Nothing is estimated: a value the source did not record stays NULL. `NO_ADAPTER` results are skipped (the company was not attempted). A run that is still in progress is skipped until it finishes or its snapshot goes stale.

It can be run by hand: `uv run python -m jobhunt.run_history`. [scrape.py](scrape.md) also calls `backfill` at the end of every run.

## Where it fits

- **Called by:** [checkpoint.py](checkpoint.md) (`rows_from_results`), [scrape.py](scrape.md) `finish_run` (`backfill`).
- **Depends on:** [live.py](live.md) (`read_snapshot`, `from_log`), [db.py](db.md), [models.py](models.md), [util.py](util.md).
- **Related tool:** [tools/retime_log_runs.py](tools/retime_log_runs.md) rebuilds durations for runs that only exist in the log.
- **DB tables:** reads `scrape_runs`, `companies`, `company_runs`; inserts `company_runs`.

## Functions and classes

### `ATTEMPTED = ("OK", "FAILED", "BLOCKED")`
- Statuses that count as an attempt and get a history row.

### `_naive_utc(value) -> datetime | None`
- Parses an ISO string (or takes a datetime) and converts it to naive UTC, the form used in the database.

### `rows_from_results(run_id, results) -> list[CompanyRun]`
- **What it does:** turns `scrape.run_company` result dicts into `CompanyRun` objects (not yet saved), with `source="run"`.
- **Field mapping:** `company_id/company_name`, `adapter`, `platform` ← `detected_platform`, `status`, `jobs` ← `jobs_returned`, `jobs_new` ← `new`, `jobs_closed` ← `closed`, `duration_s`, `requests`, `error` (cut to 500 characters), `started_at` ← `checked_at`, `finished_at` ← start + duration (or start, or now).
- **Notes:** rows without a `company_id` or with a non-attempted status are skipped.

### `_resolve(name, ids) -> int | None`
- Finds a company id by exact name, or, since the log pads/truncates names to 34 characters, by a unique match on the first 34 characters.

### `_rows_from_done(run_id, done, ids, source) -> list[CompanyRun]`
- **What it does:** turns a snapshot's or log's `done` list into `CompanyRun` rows. Skips non-attempted statuses, unknown companies, repeats of the same company, and entries with no finish time. `started_at` is computed back from the duration when there is one.

### `backfill(session) -> dict[run_id, rows]`
- **What it does:** for every scrape run with no `company_runs` rows at all: skip it if it is `running` and its snapshot is not stale; otherwise build rows from the snapshot's `done` list, or else from the log. Commits.
- **Returns:** how many rows were added per run (0 if nothing could be recovered).

### `main()`
- Runs `backfill` and logs the result per run and in total.

## Gotchas and limits

- A run is back-filled only if it has **no** rows. A run that has some rows (for example, resumed runs checkpointed live) is never topped up from the snapshot.
- A run with no snapshot and no matching log lines gets 0 rows, and will be looked at again on the next back-fill (it still has none).
- Log-based rows have no duration, so they do not count towards the planner's duration estimates.
