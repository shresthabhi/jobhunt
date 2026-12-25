# `backend/jobhunt/planner.py`

**Source:** [planner.py](../../../../backend/jobhunt/planner.py)
**In one sentence:** Decides which companies the automatic scheduler should scrape next, and in what order, using each company's recent run history.

## What it does

The scheduler ([api/scheduler.py](api/scheduler.md)) does not scrape all ~740 companies in one go. It runs short *chunks* (about `chunk_minutes` of estimated work each, set in `config.yaml`), and when one chunk ends it asks this module for the next. Because each chunk is planned from fresh statistics, a company that just failed or a host that just started rate-limiting is taken into account straight away.

For every company that has an adapter, `plan()` looks at its recent `company_runs` rows and either **skips** it (with a reason) or puts it in the **due** list with a *group* (priority), an *estimated duration*, and a *lane*.

**Lanes.** Two scrapes run side by side: `slow` and `fast`. A company goes in the slow lane if its typical run takes at least `SLOW_S` (120 s), or if its adapter is slow by nature (`workday`, `generic_browser`: a rate-limited shared host or a real browser). A company's first scrape on Oracle also goes there, because it fetches every job's detail page and can take hours. Everything else is fast. This way one long Workday company never holds up dozens of quick Greenhouse ones.

**Groups (lower runs first):**

| group | who | why |
|---|---|---|
| -1 | overdue: no success for more than `OVERDUE_H` (48 h), including companies that never succeeded | goes ahead of everything |
| 0 | fast and healthy (last run OK, typical < 120 s) | done first, back to back |
| 1 | slow but healthy | mid-day |
| 2 | failed last time (timeout, 429, 5xx…), or a Workday board whose last run did not finish paging | late, after hosts have had time to recover |

A *starvation guard* moves a company up one group if it has had no success for more than `STALE_H` (24 h). Within a group, the company that has gone longest without a success goes first; ties are broken by name.

**Skipped** (not due now), checked in this order:
1. **BLOCKED** (bot wall / HTTP 403) and tried within the last `BLOCKED_RETRY_DAYS` (7 days). A 403 can be temporary, so it is looked at again weekly.
2. **Done today:** already has an `OK` run since local midnight (in the schedule time zone). Exception: a Workday company whose `last_note` says its listing paging did not finish (`listing pagination incomplete`, or `stopped paging at …`) is not skipped; it is retried the same day (see *Workday paging retry* below).
3. **Too many attempts today:** at least `MAX_ATTEMPTS_PER_DAY` (2) runs today (reason `failed N times today`, or `attempted N times today` for a Workday paging retry). Bot checks don't count towards this; they have their own limit, `MAX_BOT_CHECKS_PER_DAY` (6), and companies refused today go after those not tried yet.
4. **Failure backoff:** after `FAILS_BEFORE_BACKOFF` (2) failures in a row, wait 1, 2, 4… days (at most `MAX_BACKOFF_DAYS`, 7) after the last attempt. Failures that say nothing about the company are treated differently: a 429 or a bot check is not counted (the host cooldown decides), and after a connection error (`ConnectTimeout`, `ConnectError`, usually a vendor outage) the wait is at most 1 day.
5. **Host cooling down:** a host this company uses answered 429/503 recently, and [crawl/cooldowns.py](crawl/cooldowns.md) says not to contact it until a set time.

Companies with no adapter are left out of both lists.

**Workday paging retry.** A Workday run can end `OK` with only part of the board listed: a list
page failed part-way (the adapter notes `stopped paging at <offset>/<total>: …`) or paging was
incomplete (`listing pagination incomplete`, the adapter's `PAGING_RETRY_NOTE`). Such a run is
partial, so it closed nothing, but the jobs it did not reach were not refreshed. When the
company's `last_note` contains either text, the planner ignores "done today" and puts the company
in group 2 (`unfinished Workday pagination`), so it is tried again later the same day, at most
`MAX_ATTEMPTS_PER_DAY` (2) attempts in all. The other skips (blocked, backoff, host cooling down)
still apply first.

## Where it fits

- **Called by:** [api/scheduler.py](api/scheduler.md) (`plan`, `next_chunk`, `LANES`, `Plan`) to start chunks and to fill `GET /schedule`; [scrape.py](scrape.md) (`timeout_for`) for per-company time limits.
- **Depends on:** [adapters/registry.py](adapters/registry.md) `adapter_for`, [adapters/runner.py](adapters/runner.md) `company_ref`, [crawl/cooldowns.py](crawl/cooldowns.md) (`active`, `key`), [adapters/workday.py](adapters/workday.md) (`PAGING_RETRY_NOTE`), [db.py](db.md), [models.py](models.md).
- **DB tables (read only):** `companies` (`status`, `error`, `last_run_at`, `last_success_at`), `company_runs` (`status`, `finished_at`, `duration_s`, `error`).
- **Files:** indirectly reads `data/scrape/host_cooldowns.json` through `cooldowns.active`.

## Functions and classes

### Constants
- `HISTORY = 5`: runs per company used for duration statistics.
- `SLOW_S = 120.0`: typical duration at or above this is "slow" (group 1, slow lane).
- `SLOW_ADAPTERS = {"workday", "generic_browser"}`: always in the slow lane.
- `SLOW_FIRST_RUN = {"oracle_hcm"}`: in the slow lane until the company's first success.
- `LANES = ("fast", "slow")`.
- `DEFAULT_EST_S = 60.0`: estimate for a company that has never run.
- `FAILED_EST_CAP_S = 600.0`: estimate cap for a company with no successful run.
- `STALE_H = 24`, `OVERDUE_H = 48`: starvation guard thresholds (hours since last success).
- `FAILS_BEFORE_BACKOFF = 2`, `MAX_BACKOFF_DAYS = 7`, `MAX_ATTEMPTS_PER_DAY = 2`, `MAX_BOT_CHECKS_PER_DAY = 6`, `BLOCKED_RETRY_DAYS = 7`.

### `class Plan`
- One due company: `name`, `group` (-1 overdue, 0 fast, 1 slow, 2 failed last time), `est_s` (expected seconds), `stale_h` (hours since last success; 10,000 if never), `reason` (human-readable), `lane` (`fast`/`slow`).
- `key` property: `(group, -stale_h, name)`, the sort order.

### `class Skip`
- One skipped company: `name`, `reason`.

### `_hosts(c, last_error) -> set[str]`
- **What it does:** the rate-limit keys (hosts) this company is likely to contact: from its API endpoint and careers URL, the Workday host taken from a `host|tenant|site` board token, and any `http…` words in its last error message. Each URL is turned into a key by `cooldowns.key`.
- **Side effects:** none (reads overrides via `company_ref`).

### `plan(now, tz) -> (list[Plan], list[Skip])`
- **What it does:** the main planner described above.
- **Inputs:** `now`, a time-zone-aware datetime; `tz`, the schedule's time zone (defines "today").
- **Returns:** due companies sorted in run order, and skipped companies with reasons.
- **Steps per company:**
  1. No adapter → ignored.
  2. History = its newest `company_runs` rows (newest first), ignoring `NO_ADAPTER` rows. The query keeps up to `max(HISTORY, MAX_ATTEMPTS_PER_DAY + FAILS_BEFORE_BACKOFF + 8)` = 12 rows per company, enough to count a long failure streak.
  3. Skip checks in the order listed above. "Failures in a row" counts rows from the newest back to the first `OK`.
  4. `est = estimate(history)`; `stale_h` from `companies.last_success_at`.
  5. Group: 2 with reason `unfinished Workday pagination` for a Workday paging retry; else 2 if the last run was not `OK`; else 1 if `est ≥ 120 s`; else 0. Then overdue (> 48 h) → -1; else stale (> 24 h) and group > 0 → group − 1.
  6. Lane: slow if `est ≥ 120 s` or the adapter is in `SLOW_ADAPTERS`, or it is in `SLOW_FIRST_RUN` and the company has never succeeded.
- **Side effects:** reads the database and the cooldown file. Loads all `company_runs` rows (newest first) to build the histories.

### `estimate(hist) -> float`
- **What it does:** expected duration in seconds. The median of the last 5 successful runs with a recorded duration. Without any success: the median of the latest 5 runs with a duration, capped at 600 s (a failed run, such as a timeout or a long 429 back-off, says little about a normal run). With no durations at all: 60 s.

### `next_chunk(due, budget_s, max_companies, lane=None) -> list[Plan]`
- **What it does:** takes companies from the front of `due` (only those in `lane`, if given) until adding the next would exceed `budget_s` seconds of estimated work or `max_companies`. Always returns at least one company if any are due, even if that one alone exceeds the budget.

### `timeout_for(est_s, floor_s, ceiling_s) -> float`
- **What it does:** a per-company time limit: 3× the typical duration, kept within `[floor_s, ceiling_s]`. With no estimate, the ceiling.
- **Notes:** [scrape.py](scrape.md) calls it with floor 600 s and ceiling 3 h.

## Data in and out

- **DB read:** `companies` (all rows, by name), `company_runs` (all rows, newest first).
- **Files read:** host cooldowns (via [crawl/cooldowns.py](crawl/cooldowns.md)).
- **Writes:** none. The planner only decides; [api/launcher.py](api/launcher.md) starts the scrape.

## Gotchas and limits

- "Today" is calendar-local in the schedule time zone; database times are naive UTC, so `plan` converts local midnight to UTC before comparing.
- A company that has never succeeded (including a brand-new one) has `stale_h = 10,000`, so it is always "overdue" (group -1) and runs first. The "never run" label in group 0 is therefore only reachable for a company with no history rows but a recent `last_success_at`; a truly new company shows as "overdue (never run; …)".
- Overdue companies that failed last time also jump to group -1, but the failure backoff check runs first, so a company in backoff is still skipped.
- Manual scrapes (API button or CLI) ignore the planner entirely: they run every selected company, including those on a cooling host.
- `plan` reads every `company_runs` row each time it is called. With years of history this query grows; it is not limited by date.
