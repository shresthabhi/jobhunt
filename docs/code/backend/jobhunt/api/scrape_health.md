# `backend/jobhunt/api/scrape_health.py`

**Source:** [scrape_health.py](../../../../../backend/jobhunt/api/scrape_health.py)
**In one sentence:** The `GET /analytics/scrape` endpoint: answers "is scraping healthy?" day by day and company by company, by comparing each company's latest results with its own history.

## What it does

Every time a scrape processes a company it writes a `company_runs` row (status `OK`, `FAILED` or `BLOCKED`, duration, jobs found, error). This endpoint turns those rows into a health report.

**Unit of analysis: the company-day.** A company's **last** attempt on a calendar day stands for that day. The day is the day the *run* started, in the schedule timezone from `config.yaml`, so a run that crosses midnight stays on one day. Re-running one company three times in an afternoon counts once, with its final result (the number of attempts is kept for display).

**Daily series** (default: last 14 days). Per day: runs, companies attempted, OK, failed (FAILED + BLOCKED), blocked, new companies (first attempt ever), jobs new, and **transitions** compared with each company's previous attempted day:

| Transition | Meaning |
|---|---|
| `stayed_ok` | OK -> OK |
| `regressed` | OK -> failed (good went bad) |
| `recovered` | failed -> OK |
| `still_failing` | failed -> failed |
| `new_ok` / `new_failed` | first attempt ever |

It also gives duration percentiles for OK and failed attempts. Percentiles use the **nearest-rank** method, so every value shown is a real observed duration, never an interpolated one.

**Per-company verdict** (default window: last 7 days). Each company with at least one attempt in the window is compared with its last attempted day *before* the window (the "baseline"), and gets one category:

| Category | Rule |
|---|---|
| `new` | no attempt before the window and only one attempted day inside it: nothing to compare |
| `flaky` | status flipped between OK and failed 2 or more times |
| `healthy` | OK at baseline and every attempted day in the window |
| `still_failing` | failed at baseline and every attempted day in the window |
| `recovered` | latest attempt OK, after failing |
| `regressed` | latest attempt failed, after being OK |

Plus flags:
- `added`: no attempt before the window.
- `jobs_drop`: latest attempt was OK but returned fewer than 50% of the median job count of earlier OK attempts in the last 30 days (only when that median is at least 5). This catches "silent failures" where a scraper still runs but misses most jobs.
- `slow`: latest duration more than 2x the median of earlier attempts and at least 30 s slower.

`missing_text` lists the companies with the most open jobs that have no description, and `paused` counts the companies in `adapters/paused.yaml`. The counts come from the indexes `ix_jobs_missing_text` and `ix_jobs_active_company`, so no description is read.

Finally, `not_in_window` lists companies that have an adapter (so could be scraped) but no attempt in the window: coverage gaps.

## Where it fits

- Mounted by [main.py](../main.md); shares the `analytics` tag with [analytics.py](analytics.md).
- Reads `company_runs` joined to `scrape_runs`, and `companies` ([models.py](../models.md)).
- Uses `adapter_for` from [adapters/registry.py](../adapters/registry.md) and `company_ref` from [adapters/runner.py](../adapters/runner.md) to decide whether a company has an adapter.
- Timezone from `config.yaml` `schedule.timezone` (falls back to UTC), via [settings.py](../settings.md).
- `company_runs` rows are written by the scrape ([checkpoint.py](../checkpoint.md) `record_company`) and, for old runs, rebuilt from logs (see [tools/retime_log_runs.py](../tools/retime_log_runs.md)).

## Endpoints

| Method + path | Parameters | Returns | Errors |
|---|---|---|---|
| `GET /analytics/scrape` | `days` (1-120, default 14): length of the daily series. `window` (1-60, default 7): days used for the per-company verdict. `full_runs_only` (bool, default false): only count runs over all companies (scope NULL), or scheduler chunks/batches (trigger `schedule` with scope starting `auto ` or `batch `); ad-hoc single-company runs are left out. | `ScrapeHealth` (below) | `422` for out-of-range values |

`ScrapeHealth` fields: `generated_at`, `timezone`, `full_runs_only`, `window_days`, `window_start`, `latest_day` (most recent day with any attempt in the series), `days` (list of `Day`), `categories` (count per category), `companies` (list of `CompanyHealth`), `with_adapter` (companies that have an adapter), `not_in_window` (list of `Unattempted`).

## Functions and classes

### Constants
- `TRANSITIONS`, `CATEGORIES` (also the sort order of companies: regressed, flaky, recovered, new, still_failing, healthy).
- `JOBS_DROP_MIN_BASELINE = 5`, `JOBS_DROP_RATIO = 0.5`, `SLOW_RATIO = 2.0`, `SLOW_MIN_S = 30.0`, `BASELINE_DAYS = 30`.

### Response models
- `Pct`: `n`, `mean`, `p50`, `p80`, `p90`, `p95`, `p99`, `max` (seconds, 1 decimal).
- `Day`: `date`, `runs`, `attempted`, `ok`, `failed`, `blocked`, `new_companies`, `jobs_new`, `transitions`, `duration_ok`, `duration_failed`, `duration_unknown` (attempts with no recorded duration, from log backfill).
- `Cell`: one window-day of a company: `status`, `duration_s`, `jobs`, `attempts`.
- `CompanyHealth`: `id`, `name`, `adapter`, `category`, `flags`, `baseline_status`, `latest_status`, `latest_at`, `history` (one `Cell` or null per window day, oldest first), `ok_days`, `attempted_days`, `flips`, `streak_status` (`OK`/`failed`), `streak_days` (consecutive attempted days with that status ending at the latest, counted over all history), `first_attempt`, `latest_duration_s`, `median_duration_s`, `latest_jobs`, `median_jobs`, `latest_error` (only when the latest attempt failed).
- `Unattempted`: `id`, `name`, `adapter`, `last_attempt`, `last_status`.

### `_Rec` (dataclass)
- Internal record of a company-day's final attempt; `ok` is `status == "OK"`.

### `_tz() -> ZoneInfo`
- Schedule timezone, or UTC if missing/invalid.

### `_rank(sorted_vals, p) -> float`
- Nearest-rank percentile: the value at position `ceil(p/100 * n)` (at least 1).

### `_pct(vals) -> Pct`
- Percentile summary, or all-null with `n=0` for no values.

### `_transition(prev, cur) -> str`
- Transition name from the previous company-day to the current one.

### `_median(vals) -> float | None`
- Median rounded to 1 decimal, or `None`.

### `scrape_health(days, window, full_runs_only, session) -> ScrapeHealth`
- **Steps:**
  1. Load every `company_runs` row (joined with its run's start time), in finish order, optionally filtered by `full_runs_only`.
  2. Keep the last attempt per company per day (in the schedule timezone), counting attempts.
  3. Build the daily series and transitions.
  4. Build per-company verdicts, flags and medians for companies attempted in the window, sorted by category order, then by number of non-`added` flags (more first), then name.
  5. List companies with an adapter but no attempt in the window.
- **Side effects:** read-only.

## Data in and out

- **Reads:** `company_runs` (`company_id`, `status`, `duration_s`, `jobs`, `jobs_new`, `error`, `finished_at`, `run_id`, `adapter`), `scrape_runs` (`started_at`, `scope`, `trigger`), `companies` (all; `name`, `adapter_tag` and fields used by `company_ref`).
- **Writes:** nothing.

## Gotchas and limits

- It loads **all** `company_runs` rows on every call (no date limit in SQL), so it gets slower as history grows.
- "Failed" includes `BLOCKED` everywhere (status is not `OK`).
- Companies deleted from `companies` are skipped in the per-company list.
- `today` is the current date in the schedule timezone; days with no attempts still appear in the series with zeros.
