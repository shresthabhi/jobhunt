# `backend/jobhunt/api/scheduler.py`

**Source:** [scheduler.py](../../../../../backend/jobhunt/api/scheduler.py)
**In one sentence:** A background clock inside the API that, once a minute, first resumes any scrape runs that died (and marks dead match runs failed) and then (inside a daytime window) starts the next small batch of companies to scrape in each of two lanes.

## What it does

Instead of one big nightly scrape, scheduled scraping is a **continuous queue** that runs inside a daytime window set in `config.yaml` (`schedule.window_start`, `schedule.window_end`, `schedule.timezone`). The queue is switched on with the environment variable `JOBHUNT_SCHEDULER_ENABLED=true`.

**Two lanes.** Companies are split into a `slow` lane (Workday, browser-driven sites, and anything whose typical run is long) and a `fast` lane (the rest). Each lane runs one **chunk** at a time: a list of companies whose estimated work adds up to about `chunk_minutes` of wall time. The lanes run side by side, so one long Workday company never holds up dozens of quick Greenhouse ones. A manual scrape pauses both lanes.

**The one-minute tick.** A timer fires every 60 seconds (and once immediately at start-up). Each tick does, in order:

1. **Recovery** (if enabled; `JOBHUNT_AUTO_RESUME`, default on): `launcher.recover()` marks scrape runs whose process died as `interrupted` and resumes them. Then `match_launcher.recover()` marks match runs whose process died as `failed` with error `interrupted` (they are not restarted; see [matching/launcher.py](../matching/launcher.md)). The match step has its own `try`, so a matching error cannot stop scrape recovery. This runs inside or outside the window, and even when the queue itself is disabled. Any error here is logged and swallowed so it can never stop step 2.
2. **Queue** (if enabled and the window config is present): if now is inside the window, for each lane that is idle, ask [planner.py](../planner.md) for the next chunk and start it with [launcher.py](launcher.md).

Because each chunk is short, when one ends the next starts within a minute, planned from fresh statistics. Nothing waits for a fixed time slot. When every company is done for the day, the planner returns empty chunks and the scheduler just idles.

**Window end is soft:** a chunk that is already running finishes; nothing new starts. Companies not reached carry over and, being stale, move up the queue tomorrow. Checking against the wall clock every minute also copes with a laptop that was asleep: it simply continues with the most overdue companies when it wakes inside the window.

## Where it fits

- Started and stopped by [main.py](../main.md) in the app's lifespan: `scheduler.start(queue=settings.scheduler_enabled, recovery=settings.auto_resume)` and `scheduler.stop()`.
- Uses [launcher.py](launcher.md) (`recover`, `lane_busy`, `lane_scope`, `start`, `AlreadyRunning`).
- Uses [matching/launcher.py](../matching/launcher.md) (`recover`), imported as `match_launcher`.
- Uses [planner.py](../planner.md) (`plan`, `next_chunk`, `LANES`, `Plan`) to decide what is due and in what order.
- Reads `config.yaml` via `load_user_config` in [settings.py](../settings.md).
- Opens its own DB sessions with `SessionLocal` from [db.py](../db.md).
- Read by [admin.py](admin.md) (`GET /schedule` uses `window_config`, `status`, `next_run`).
- Library: APScheduler's `BackgroundScheduler` (runs jobs on a background thread).

## Functions and classes

### Constants and module state
- `JOB_ID = "queue_tick"`: APScheduler job id.
- `DEFAULT_CHUNK_MINUTES = 10`, `DEFAULT_CHUNK_MAX_COMPANIES = 25`: defaults when `config.yaml` leaves them out.
- `LANE_CONCURRENCY = {"fast": 8, "slow": 4}`: how many companies a lane's child scrapes at once.
- `_scheduler`: the running `BackgroundScheduler` or `None`. `_queue_on`: whether the queue part is active.

### `class Window` (frozen dataclass)
- **Fields:** `tz` (ZoneInfo), `start`, `end` (times of day), `chunk_minutes`, `chunk_max_companies`.
- `contains(now) -> bool`: `start <= time-of-day(now) < end`.
- `next_start(now) -> datetime`: the next opening time: today if it has not happened yet, else tomorrow.

### `_hhmm(v) -> time`
- Parses `"HH:MM"` (or anything that stringifies to it) into a `time`.

### `window_config() -> Window | None`
- **What it does:** reads `schedule` from `config.yaml`. Returns `None` if `window_start` or `window_end` is missing. Timezone defaults to UTC.
- **Raises:** `ValueError` if `window_end <= window_start` (windows crossing midnight are not supported).

### `next_chunk(w, now, lane=None) -> list[planner.Plan]`
- **What it does:** asks the planner for all due companies, then picks a chunk for `lane`.
- **Budget:** `chunk_minutes * 60 * LANE_CONCURRENCY[lane]` seconds of estimated single-company work, because a lane runs that many companies in parallel (fast: 10 min x 8 = 80 company-minutes by default). At most `chunk_max_companies` companies.

### `_tick() -> None`
- **What it does:** the queue step. Returns at once if there is no window config or now is outside the window. Otherwise, for each lane in `planner.LANES` (`fast`, `slow`):
  - skip if `launcher.lane_busy` says the lane is busy;
  - get `next_chunk`; skip if empty (lane done, cooling down or backing off for today);
  - start it with `launcher.start(trigger="schedule", companies=[names], scope="auto <lane>: N companies, ~M min", concurrency=LANE_CONCURRENCY[lane], lane=lane)`.
  - `AlreadyRunning` is silently ignored (another start won the race).
- **Side effects:** may spawn scrape child processes.

### `_recover() -> None`
- Opens a session and calls `launcher.recover` (scrape runs). Then, in its own `try`, opens another session and calls `match_launcher.recover` (match runs); an error there is logged and does not reach the caller.
- Only runs when recovery is on. With `JOBHUNT_AUTO_RESUME=false`, dead match runs are still caught at API start-up ([main.py](../main.md)) and when the run page asks for a run ([api/matches.py](matches.md)).

### `_make_tick(queue, recovery) -> callable`
- Builds the function APScheduler calls every minute: recovery first (exceptions logged, never raised), then `_tick()` if `queue`.

### `start(queue=True, recovery=True) -> None`
- **What it does:** starts the timer.
- If `queue` is requested but `config.yaml` has no window, logs a warning and turns the queue off.
- If neither queue nor recovery is wanted, does nothing.
- Creates a `BackgroundScheduler` (in the window's timezone, else UTC) with one interval job: every 60 s, `coalesce=True` (missed ticks collapse into one), `max_instances=1` (ticks never overlap), no misfire grace limit, first run immediately.
- **Side effects:** starts a background thread; logs what is on.

### `stop() -> None`
- Turns the queue flag off and shuts the scheduler down without waiting for a running tick.

### `status() -> dict`
- **What it does:** a summary for `GET /schedule`.
- **Returns:** `lanes` (count of due companies per lane), `due` (count), `due_minutes` (sum of estimates), `skipped` (reason -> count, with reasons grouped: anything "cooling down" becomes `host cooling down`, anything "failures in a row" becomes `failure backoff`, other reasons are cut at `;` or ` until`), `next` (first 10 due companies with reason and lane). With no window config, all are empty/zero.
- **Notes:** works even when the queue is disabled; it only reads planner output.

### `next_run() -> datetime | None`
- **What it does:** when the next chunk is expected to start.
- `None` if the scheduler is not running, the queue is off, or there is no window.
- `now` if inside the window and something is due.
- Tomorrow's window start if inside the window but nothing is due.
- Otherwise the next window opening.

## Data in and out

- **Config:** `config.yaml` keys `schedule.window_start`, `schedule.window_end`, `schedule.timezone`, `schedule.chunk_minutes`, `schedule.chunk_max_companies`.
- **Env:** `JOBHUNT_SCHEDULER_ENABLED` (queue), `JOBHUNT_AUTO_RESUME` (recovery), read through [settings.py](../settings.md) by `main.py`.
- **DB:** indirectly, through planner (reads `companies`, `company_runs`) and launcher (reads/writes `scrape_runs`, `run_errors`); the matching launcher (reads/writes `match_runs`).
- **Files:** planner reads `data/scrape/host_cooldowns.json` (see [crawl/cooldowns.py](../crawl/cooldowns.md)).

## Gotchas and limits

- The window must start and end on the same day; an overnight window raises `ValueError`. That error is raised inside `window_config()`, which `_tick`, `status` and `next_run` all call, so a bad config breaks the queue tick (logged by APScheduler) and `GET /schedule` (HTTP 500). With the queue enabled it is also raised by `start()` itself, during API start-up.
- A manual scrape blocks both lanes until it finishes.
- `_tick` only checks lanes in order `fast` then `slow`; both are started in the same tick if both are idle.
- `chunk_minutes` is an estimate based on past durations; a chunk can run longer.
- Recovery ignores the window on purpose: an interrupted chunk is resumed even at night.
