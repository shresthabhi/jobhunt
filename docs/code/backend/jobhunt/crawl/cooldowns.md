# `backend/jobhunt/crawl/cooldowns.py`

**Source:** [cooldowns.py](../../../../../backend/jobhunt/crawl/cooldowns.py)
**In one sentence:** Remembers, in a small JSON file, which websites recently told the scraper to slow down, so the scheduler keeps away from them for a while even in later runs.

## What it does

When a site answers HTTP 429 ("Too Many Requests") or 503 ("Service Unavailable"), [polite.py](polite.md)'s `DomainLimiter` pauses that site for the current run. That pause lives in memory and disappears when the run ends. This module adds a longer memory: it writes "don't contact this domain before time T" to `data/scrape/host_cooldowns.json`. T is at least `crawl.host_cooldown_minutes` (default 30) minutes ahead, or longer if the site asked for a longer pause.

The scheduler's planner ([planner.py](../planner.md)) reads the active cooldowns and skips companies whose hosts are cooling down, instead of spending each company's retries on a site that is already refusing. A manual scrape ignores cooldowns and still runs them.

## Where it fits

- Written by `DomainLimiter.throttled` in [polite.py](polite.md).
- Read by [planner.py](../planner.md) (`active`, `key`), which the [scheduler](../api/scheduler.md) uses.
- Keys come from `polite.throttle_key` (registrable domain; full host on Oracle), imported late to avoid a circular import.
- Settings: `data_dir` and `config.yaml` `crawl.host_cooldown_minutes` via [settings.py](../settings.md).

## Functions and classes

### `DEFAULT_MINUTES = 30`
- Minimum cooldown when `config.yaml` does not set one.

### `_path() -> Path`
- `<data_dir>/scrape/host_cooldowns.json`.

### `key(url) -> str`
- The cooldown key for a URL: `polite.throttle_key(url)`, e.g. `myworkdayjobs.com`, or `acme.fa.em2.oraclecloud.com` on Oracle.

### `_load() -> dict[str, str]`
- Reads the file as `{key: ISO timestamp}`; returns `{}` if it is missing or not valid JSON.

### `_save(d) -> None`
- Writes to a temporary file in the same folder, then atomically renames it over the real file, so the API process never reads a half-written file.

### `minutes() -> float`
- `config.yaml` `crawl.host_cooldown_minutes`, or 30.

### `record(url, pause_s, now=None) -> None`
- **What it does:** sets the domain's cooldown to `now + max(pause_s, minutes()*60)`, but only if that is later than any cooldown already stored.
- **Side effects:** rewrites the JSON file. File errors are logged, never raised.

### `active(now=None) -> dict[str, datetime]`
- **Returns:** `{key: cooling-until}` for every entry still in the future (naive UTC). Unparseable entries are skipped.

## Data in and out

- **File:** `data/scrape/host_cooldowns.json`, e.g. `{"myworkdayjobs.com": "2026-12-01T10:45:00"}` (naive UTC, seconds precision).
- **DB / network:** none.

## Gotchas and limits

- Expired entries are never deleted; they are just ignored by `active`.
- `record` is a read-modify-write without a cross-process lock. If two scrape processes (for example the fast and slow lanes) record at the same instant, one update can be lost. The rename makes each write atomic but does not merge them.
- The cooldown is per registrable domain, so one Workday tenant's 429 cools down every company on `myworkdayjobs.com`. Oracle is the exception: only the customer that refused us cools down.
