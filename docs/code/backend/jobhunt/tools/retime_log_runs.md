# `backend/jobhunt/tools/retime_log_runs.py`

**Source:** [retime_log_runs.py](../../../../../backend/jobhunt/tools/retime_log_runs.py)
**In one sentence:** A one-off repair tool that works out how long each company took in old scrape runs, which only have `scrape.log` lines and no recorded durations, and writes those durations into `company_runs`.

## What it does

Scrape runs from before live progress snapshots existed (the docstring names runs 17-27) have `company_runs` rows rebuilt from `scrape.log`, but no duration, which leaves gaps in the scrape-health charts ([api/scrape_health.py](../api/scrape_health.md)). The log does record when each company **finished** (to the millisecond), as numbered lines `[k/n] <company name>`. And the scraper of that time started companies in name order through a first-in-first-out queue with `C` slots (the run's concurrency). So start times can be reconstructed exactly:

- company number `k` (0-based, in name order) started at the run start if `k < C`;
- otherwise it started when the `(k-C+1)`-th finished company freed its slot.

Duration = finish - start, minus any time the Mac was asleep in between. Sleep periods come from macOS power-management logs (`pmset -g log`); the scraper's own timer also stopped during sleep, so subtracting sleep makes the numbers comparable.

```
uv run python -m jobhunt.tools.retime_log_runs RUN_ID:CONCURRENCY ... [--check RUN_ID:C] [--dry-run]
```

`--check RUN:C` reconstructs a run that **does** have real durations in its live snapshot and prints how many match within 1 second (the docstring records run 53: 294/300, run 30: 27/27). Updated rows get `source = 'log_timed'`.

## Where it fits

- Standalone maintenance tool, run by hand.
- Reads `data/scrape/scrape.log` and live snapshots via `snapshot_path` from [live.py](../live.md).
- Reads `companies`, `scrape_runs`; updates `company_runs` ([models.py](../models.md)).
- The resulting durations feed [api/scrape_health.py](../api/scrape_health.md) and the scheduler's estimates in [planner.py](../planner.md).

## Functions and classes

### `LINE`
- Regex for a scrape log line: `YYYY-MM-DD HH:MM:SS,mmm INFO jobhunt.scrape: [k/n] <34-character name field> `.

### `sleep_intervals() -> list[tuple[datetime, datetime]]`
- Runs `pmset -g log` and pairs each `Sleep` with the next `Wake`/`DarkWake` into `(asleep_from, awake_at)` in UTC. Lines whose 5th word is `Requests` are ignored. Returns `[]` if `pmset` is not available (non-macOS).

### `_asleep(a, b, sleeps) -> float`
- Seconds of sleep overlapping the interval `[a, b]`.

### `reconstruct(run, concurrency, names, sleeps) -> dict[str, tuple]`
- **What it does:** returns `{company name: (start_utc, finish_utc, awake_seconds)}` for one run.
- **Steps:** read log lines between the run's start and finish (+1 s); log times are local and converted to UTC. If several runs overlap in the log, keep only the lines with the most common total `n`. Require the counter to go 1, 2, 3, ... without gaps. Map each 34-character name to exactly one company. Use the full company list as the start order when the run covered all companies, else the sorted names that finished. Apply the start-time rule above.
- **Raises:** `SystemExit` with a message on counter gaps or an ambiguous name.
- **Side effects:** reads `scrape.log`.

### `_pair(v) -> tuple[int, int]`
- Parses `"RUN_ID:CONCURRENCY"`.

### `main()`
- For each `--check`, compares reconstruction with the run's live snapshot (`done` entries with `duration_s`) and prints the match rate and 3 worst differences.
- For each `RUN:C`, updates that run's `company_runs` rows whose `source` is `log` or `log_timed`: `started_at`, `finished_at`, `duration_s` (1 decimal), `source = 'log_timed'`. Prints how many rows were timed.
- Commits, or rolls back with `--dry-run`.

## Data in and out

- **Reads:** `data/scrape/scrape.log`, `pmset -g log` output, live snapshot JSON for `--check`, `companies.name`, `scrape_runs.started_at`/`finished_at`.
- **Writes:** `company_runs.started_at`, `finished_at`, `duration_s`, `source`.

## Gotchas and limits

- Only valid for runs made by the old scraper that started companies strictly in name order with a FIFO semaphore. Using it on newer runs would give wrong numbers.
- The start order of full runs uses **today's** company list. If companies were added or renamed since the run, positions shift and start times become wrong; `--check` is the way to verify.
- Log timestamps are interpreted in the machine's current local timezone.
- Sleep detection only works on macOS.
