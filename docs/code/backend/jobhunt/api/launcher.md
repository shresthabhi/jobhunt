# `backend/jobhunt/api/launcher.py`

**Source:** [launcher.py](../../../../../backend/jobhunt/api/launcher.py)
**In one sentence:** Starts, resumes, recovers and cancels scrape runs by launching `python -m jobhunt.scrape` as a separate child process, and decides whether a new scrape is allowed to start right now.

## What it does

A scrape can run for hours and may drive a real browser. Running it inside the API process would make the API slow or unresponsive, so the API (and the scheduler) start it as a **child process**: a separate program, `python -m jobhunt.scrape ...`. That is exactly the same command `make scrape` runs, so there is only one scrape code path. The child's output is appended to `data/scrape/api_scrape.log`.

**Who may run at the same time.** There are two kinds of starts:

- **Manual** (from `POST /scrape` or a resume of a manual run): runs alone. It is refused while any scrape is running, whether started by the API, the scheduler or a terminal.
- **Scheduler lanes** (`lane="fast"` or `lane="slow"`): the scheduler keeps one "chunk" (a small batch of companies) per lane running, and the two lanes may run side by side. A lane may not start while its own previous chunk is running, while a manual scrape is running, or while any non-scheduler run is going. Scheduler runs are recognised by their `scope` label, which starts with `"auto <lane>:"`.

**Recovery.** Every run records the process id (pid), host name and a heartbeat in the `scrape_runs` table (see [checkpoint.py](../checkpoint.md)). `recover()` looks for runs still marked `running` whose process is gone, marks them `interrupted`, and relaunches each with `--resume RUN_ID`, which continues with only the companies that run had not finished. It is called once a minute by [scheduler.py](scheduler.md) (the first tick fires at API start-up), so a run survives a crash, a reboot or a backend restart.

**Survives API restarts.** Each child is started in its own process session (`start_new_session=True`). Restarting the API, including the dev server's auto-reload, does not kill a running scrape.

## Where it fits

- Called by [admin.py](admin.md) (`POST /scrape`, `GET /scrape`, `GET /scrape/live`, `POST /runs/{id}/resume`, `POST /runs/{id}/cancel`) and by [scheduler.py](scheduler.md) (`_tick` and the recovery tick).
- Depends on [checkpoint.py](../checkpoint.md) for run states (`RUNNING`, `INTERRUPTED`, `FAILED`, `DONE`, `CANCELLED`), `is_alive`, `mark_orphans`, `resume_targets`, `reserve_for_resume`, `this_host`, `NotResumable`.
- Launches [scrape.py](../scrape.md) as `python -m jobhunt.scrape`.
- Reads and writes the `scrape_runs` table (`ScrapeRun` in [models.py](../models.md)).
- Writes `data/scrape/api_scrape.log` (appends a header line per launch, then the child's stdout/stderr).
- Settings from [settings.py](../settings.md) (`REPO_ROOT`, `data_dir`).

## Functions and classes

### Module state: `_lock`, `_procs`
- `_lock` is a thread lock so two requests (or a request and a scheduler tick) cannot both pass the "is anything running?" check and start two scrapes.
- `_procs` maps a lane (`"fast"`, `"slow"`, or `None` for manual) to `(Popen object, started_at)` for children started by **this** API process. It is in memory only; after an API restart it is empty and the DB (`active_runs`) is what tells the launcher a run is still going.

### `class AlreadyRunning(Exception)`
- Raised when a start is refused because something is running. The message says what (pid or run id). [admin.py](admin.md) turns it into HTTP 409.

### `log_file() -> Path`
- **Returns:** `<data_dir>/scrape/api_scrape.log`.

### `lane_scope(lane) -> str`
- **Returns:** the scope prefix for a lane, e.g. `"auto fast:"`.

### `active_runs(session) -> list[ScrapeRun]`
- **What it does:** scrape runs with status `running` whose process is really alive (`checkpoint.is_alive`: pid check on this machine, heartbeat younger than 180 s elsewhere). Newest first.
- **Side effects:** read-only.

### `lane_of(run) -> str | None`
- **What it does:** `"fast"`/`"slow"` for a scheduler chunk (trigger `schedule` and scope `"auto <lane>: ..."`), else `None` (manual).
- **Notes:** used when resuming, so a resumed chunk goes back into its own lane.

### `active_run(session) -> ScrapeRun | None`
- The newest live run, or `None`.

### `child(lane="*") -> tuple[int | None, datetime | None]`
- **What it does:** `(pid, started_at)` of a still-running child this process started, for one lane (`None` = manual) or any lane with `"*"`. `(None, None)` if none.
- **Notes:** checks `Popen.poll()`, so finished children are ignored even though they stay in `_procs`.

### `lane_busy(session, lane) -> str | None`
- **What it does:** the reason a scheduler chunk for `lane` cannot start now, or `None` if it can.
- **Busy when:** this lane's child is running; a manual child is running; or a live run in the DB is (a) not scheduler-triggered, (b) this lane's chunk, or (c) a scheduler run without an `"auto "` scope (an older batch style). A live run of the *other* lane does not block.

### `start(session, *, trigger, companies=None, adapters=None, concurrency=8, batch=None, scope=None, lane=None, resume_run_id=None) -> tuple[int, datetime]`
- **What it does:** checks it is allowed to start, builds the command line, and launches the child.
- **Inputs:**
  - `trigger`: label stored on the run (`api`, `schedule`, ...).
  - `companies`: exact company names (adds `--exact` plus one `--company` each).
  - `adapters`: adapter tags (`--adapter`).
  - `concurrency`: how many companies the child scrapes at once.
  - `batch`: `"I/N"` slice (`--batch`).
  - `scope`: label for the run (`--scope`), used by the scheduler for `"auto <lane>: ..."`.
  - `lane`: scheduler lane, or `None` for a manual start.
  - `resume_run_id`: continue this run (`--resume ID`) instead of creating a new one; the run's stored options win inside the child.
- **Returns:** `(pid, started_at)`.
- **Raises:** `AlreadyRunning` (lane busy; or, for manual, any API child or any live run).
- **Side effects:** spawns a process (working directory `backend/`, stdin closed, stdout+stderr appended to `api_scrape.log`, own session); records it in `_procs[lane]`; for a resume, calls `checkpoint.reserve_for_resume`, which immediately marks the run `running` with the new pid/host/heartbeat so the next recovery tick cannot launch it a second time before the child has claimed it.

### `resume(session, run_id) -> tuple[int, datetime]`
- **What it does:** relaunches an interrupted or failed run with the companies it has not finished.
- **Rules:**
  - Missing run or not a scrape run: `NotResumable`.
  - Status `done` or `cancelled`: `NotResumable`.
  - No `planned` company list (run from before checkpoints existed): `NotResumable`.
  - Status `running` and the process is alive: `AlreadyRunning`. If it is marked running but dead, `mark_orphans` first flips it to `interrupted`.
- **Then:** calls `start(...)` with the run's trigger, its lane (`lane_of`), `resume_run_id=run_id`, and the concurrency stored in `run.options` (default 8).

### `recover(session) -> list[int]`
- **What it does:** the self-healing step.
  1. `checkpoint.mark_orphans`: every `running` scrape run whose process is gone becomes `interrupted` (and gets a `run_errors` row saying so).
  2. For each `checkpoint.resume_targets` run (interrupted, has a plan, resumed fewer than 5 times, started within the last 48 hours; newest first) it calls `resume`.
  3. A run that cannot be resumed right now (`AlreadyRunning` / `NotResumable`) is logged at INFO and skipped; it is tried again on the next tick.
- **Returns:** ids of runs actually resumed (each logged at WARNING).
- **Notes:** since a manual start refuses while anything runs, at most one manual run is resumed per tick; scheduler chunks go back into their own lanes.

### `cancel(session, run_id) -> bool`
- **What it does:** stops a run for good. If its status is `running`, `interrupted` or `failed`, it is set to `cancelled` with `finished_at = now` and committed **before** any signal is sent. A cancelled run is never resumed. (`checkpoint.finish` only changes runs still marked `running`, so the child's own exit does not overwrite `cancelled`.)
- **Stopping the process:** only if the run is alive and its `host` is this machine. It sends SIGTERM (a polite "please stop" signal) to the whole process group first (API-started children lead their own group, so this also reaches the browser and other sub-processes); if there is no such group (a run started from a terminal) it signals the pid alone.
- **Returns:** `True` if a process was signalled. `False` if the run was not in a cancellable state, was not alive, ran on another machine, or the process had already gone.
- **Raises:** `NotResumable` if the run id does not exist.

## Data in and out

- **DB:** reads `scrape_runs` (`kind`, `status`, `trigger`, `scope`, `planned`, `options`, `pid`, `host`, `heartbeat_at`, `started_at`); writes `status`, `finished_at` (cancel) and, through checkpoint, `pid`/`host`/`heartbeat_at`/`status` (resume) and `run_errors` rows (orphans).
- **Files:** appends to `data/scrape/api_scrape.log`.
- **Processes:** spawns `python -m jobhunt.scrape`; may send SIGTERM.

## Gotchas and limits

- `_procs` is per API process and in memory. Liveness after a restart relies on the DB pid/heartbeat check in [checkpoint.py](../checkpoint.md).
- Cancelling a run that is running on another machine only marks it cancelled; that machine's process keeps going until it notices (it will not be able to change the run's status).
- A resumed run keeps its original options (concurrency, cache TTL) from `scrape_runs.options`; the `concurrency` passed by `resume` is only the launch flag.
- The module docstring says `recover()` is also called "once at API start-up"; in the code this happens because the scheduler's first tick runs immediately, not through a separate call.
