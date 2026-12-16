# `backend/jobhunt/checkpoint.py`

**Source:** [checkpoint.py](../../../../backend/jobhunt/checkpoint.py)
**In one sentence:** Keeps track of each scrape run's life (running, done, failed, interrupted, cancelled) and saves a "checkpoint" after every company, so a run that stops part-way can be picked up again with only the companies it had not finished.

## What it does

A full scrape can take hours. Laptops sleep, people press Ctrl-C, the API gets restarted, and occasionally the power goes. Without checkpoints, all the work of a long run would be lost or would have to be redone from the start.

This module solves that in three parts:

1. **A plan.** When a run starts, the list of company ids it must cover is written to `scrape_runs.planned`, together with the options it was started with (`options`: concurrency and cache lifetime).
2. **A checkpoint per company.** Each time one company finishes, one database transaction saves its `company_runs` row (this row *is* the checkpoint), updates the company's status in `companies`, adds to the run's running totals, and for failures adds a `run_errors` row. The jobs themselves were already committed a moment earlier by [storage.py](storage.md).
3. **Signs of life.** The scrape process stores its `pid` (process id: the number the operating system gives a running program) and `host` (machine name), and refreshes `heartbeat_at` every 30 seconds.

A *supervisor* (the API process, through [api/launcher.py](api/launcher.md) and the one-minute tick in [api/scheduler.py](api/scheduler.md)) uses those signs of life to spot runs whose process has died, marks them `interrupted`, and starts `python -m jobhunt.scrape --resume RUN_ID`. The resumed process re-runs `planned` minus the companies that already have a checkpoint row.

The module is split into a **writer side** (used by the scrape process) and a **supervisor side** (used by the API process).

## Where it fits

- **Called by the scrape process:** [scrape.py](scrape.md) uses `create_run`, `claim`, `heartbeat`, `record_company`, `finish`, `HEARTBEAT_EVERY_S` and the status constants.
- **Called by the API:** [api/launcher.py](api/launcher.md) (`is_alive`, `mark_orphans`, `resume_targets`, `reserve_for_resume`, `NotResumable`, `this_host`, status constants) and [api/admin.py](api/admin.md) (`is_alive`, `NotResumable`) for `/runs/{id}/resume`, `/runs/{id}/cancel` and the live view.
- **Called by the matching launcher:** [matching/launcher.py](matching/launcher.md) uses only `_pid_alive(pid, "jobhunt.matching")`, to tell whether a match run's child process is still alive. Match runs have no checkpoints and are never resumed.
- **Depends on:** [run_history.py](run_history.md) `rows_from_results` (to build the `company_runs` row), [db.py](db.md), [models.py](models.md), [util.py](util.md).
- **DB tables:** `scrape_runs` (read/write), `company_runs` (insert, read), `companies` (status columns), `run_errors` (insert).
- **Files:** none.

## Run states

| status | meaning | who sets it |
|---|---|---|
| `running` | a process is (or should be) working on it | `create_run`, `claim`, `reserve_for_resume` |
| `done` | every planned company finished | `finish(DONE)` from `scrape.finish_run` |
| `failed` | the run aborted on an unexpected error | `finish(FAILED)` in `scrape.run`; resumable by hand only |
| `interrupted` | stopped (Ctrl-C / SIGTERM) or its process vanished | `finish(INTERRUPTED)`, `mark_orphans`; resumed automatically |
| `cancelled` | a person stopped it for good | `api/launcher.cancel`; never resumed |

## What happens when…

### …you press Ctrl-C (or the process gets SIGTERM)

1. Ctrl-C sends SIGINT. `asyncio.run` turns it into a cancellation of the running scrape; for SIGTERM, the handler in `scrape.main` calls `sys.exit(143)`, which unwinds in the same way.
2. In `scrape._scrape_all`, the gather of company tasks fails, so every other company task is cancelled and waited for.
3. `scrape._run` stops the heartbeat task and writes the live snapshot one last time (phase `failed`).
4. `scrape.run` catches the stop (`KeyboardInterrupt`, `SystemExit` or `CancelledError`) and calls `finish(run_id, INTERRUPTED, "run stopped: …")`: status `interrupted`, `finished_at` set, a `run_errors` row added.
5. Companies already checkpointed stay checkpointed. A company that was mid-way has no `company_runs` row, so it will be redone. If its jobs were being saved in a worker thread at that moment, Python lets that thread finish before exiting (asyncio cannot stop a thread), so those jobs may already be in `jobs`; that is harmless because saving is an upsert.
6. Within about a minute, if the API is running with auto-resume on, `launcher.recover` sees an `interrupted` run and relaunches it with `--resume`. (If you want the run to stay stopped, cancel it instead: `POST /runs/{id}/cancel`.)

### …the process is killed with `kill -9`, crashes hard, or the power goes

1. No Python code runs: the run stays `running` in the database, with the dead process's `pid` and `host`, and `heartbeat_at` stops moving.
2. Every completed company is safe: each was committed by `record_company` as it finished. SQLite's WAL journal (see [db.py](db.md)) means a transaction is either fully saved or not at all.
3. On the next recovery tick (every minute while the API runs, and immediately when the API starts, e.g. after a reboot), `mark_orphans` checks each `running` scrape run with `is_alive`:
   - same host and a stored pid: it asks the operating system whether that pid exists (`os.kill(pid, 0)`, which sends no signal) and whether its command line contains `jobhunt.scrape` (so a pid reused by another program after a reboot doesn't count). Gone or not ours → dead.
   - another host: dead if no heartbeat for `HEARTBEAT_STALE_S` (180 s).
   - very old runs with no heartbeat at all: dead after `LEGACY_STALE` (12 h).
4. Dead runs become `interrupted` with a `run_errors` row "run interrupted: its process stopped without finishing".
5. `resume_targets` then picks them up (rules below) and the launcher starts a resume child. `reserve_for_resume` immediately marks the run `running` with the child's pid and counts the attempt (`resume_count + 1`), so the next tick doesn't launch it twice and a child that dies at once still uses up an attempt.
6. The child calls `claim`, which works out the companies left to do and carries on.

### …the laptop sleeps

1. The scrape process is frozen, not dead. Its heartbeat stops updating, but its pid still exists.
2. On the same machine `is_alive` trusts the pid over the heartbeat, so the run is **not** marked interrupted, even after hours asleep. This is the reason the pid check comes first.
3. The API process is frozen too, so no recovery tick runs during sleep. The scheduler checks the wall clock every minute, so it catches up when the machine wakes.
4. On wake the scrape simply continues. Requests that were open when it slept may fail or time out and be retried by the HTTP client; a company whose fetch failed is recorded as `FAILED` like any other failure.
5. On a *different* machine reading the same database (not the normal set-up) only the heartbeat is visible, so a run asleep for more than 3 minutes would look dead there.

### …the API is restarted (or `uvicorn --reload` restarts it)

1. Scrape processes started by the API are launched in their own process session (`start_new_session=True` in the launcher), so stopping or reloading the API does **not** stop them. They keep scraping and checkpointing.
2. The API forgets its in-memory list of children, but it does not need it: it decides "is a scrape running?" from `scrape_runs` + `is_alive`.
3. When the API starts again, `scheduler.start` runs its first tick right away. With auto-resume on (`JOBHUNT_AUTO_RESUME`, default true), `launcher.recover` marks any run whose process died while the API was down as `interrupted` and resumes it. Runs that are still alive are left alone.
4. If both the queue and auto-resume are off, no tick runs and nothing is resumed automatically; use `make resume RUN=ID` or `POST /runs/{id}/resume`.

## Functions and classes

### Constants
- `HEARTBEAT_EVERY_S = 30`: how often the scrape process refreshes `heartbeat_at`.
- `HEARTBEAT_STALE_S = 180`: no heartbeat for this long (and no way to check the pid) means dead. Generous so that a busy machine or a slow save never looks like a crash.
- `MAX_AUTO_RESUMES = 5`: after 5 resumes a run is left for a person to look at.
- `RESUME_WITHIN = 48 hours`: interrupted runs that started longer ago are not auto-resumed; the [planner](planner.md) will cover those companies anyway.
- `LEGACY_STALE = 12 hours`: for runs created before heartbeats existed.
- `RUNNING, DONE, FAILED, INTERRUPTED, CANCELLED`: the status strings.

### `this_host() -> str`
- The machine's host name (`socket.gethostname()`).

### `_pid_alive(pid, module="jobhunt.scrape") -> bool`
- **What it does:** asks the operating system whether a process with this id exists, using `os.kill(pid, 0)` (a "signal 0" probe that delivers nothing), then reads its command line with `ps -p PID -o command=` and checks it contains `module`.
- **Inputs:** `module` is the name the worker was started with (`python -m <module>`). Scrape code uses the default, `jobhunt.scrape`; [matching/launcher.py](matching/launcher.md) passes `jobhunt.matching` to check match-run children.
- **Returns:** `False` for no pid, "no such process", a process owned by another user, or a process whose command line does not contain `module` (a pid reused after a reboot). If `ps` itself can't be run it answers `True`, preferring "still alive" over starting a duplicate.

### `is_alive(run) -> bool`
- **What it does:** decides whether some process is still working on a run.
- **Rules:** not `running` → `False`. Same host with a pid → the pid check decides. Otherwise → heartbeat newer than 180 s. No heartbeat at all → started less than 12 h ago.
- **Side effects:** none.

### `create_run(*, kind="scrape", trigger, scope, company_ids, options) -> int`
- **What it does:** inserts a `scrape_runs` row with status `running`, `planned = company_ids`, `options`, this process's `pid` and `host`, `heartbeat_at = now`, `resume_count = 0`.
- **Returns:** the new run id.

### `done_company_ids(session, run_id) -> set[int]`
- The company ids that already have a `company_runs` row for this run (that is, are checkpointed).

### `class NotResumable(Exception)`
- Raised when a run cannot be resumed; the message says why.

### `claim(run_id) -> (ScrapeRun, list[Company])`
- **What it does:** lets the current process take over a run.
- **Refuses (`NotResumable`) when:** the run doesn't exist or isn't a scrape; it is `done` or `cancelled`; it is `running`, alive, and owned by a different pid; or it has no `planned` list (started before checkpoints existed).
- **Then:** computes `todo = planned − checkpointed`, sets status `running`, clears `finished_at`, stores this pid/host and a fresh heartbeat, commits. `resume_count` goes up here only for a hand-started resume (run not already `running`); launcher-started resumes were counted by `reserve_for_resume`.
- **Returns:** the run row and the `Company` rows still to do, in plan order (ids no longer in `companies` are dropped).
- **Notes:** a `failed` run can be claimed (manual resume). The pid check is what lets a child that the launcher already reserved (with the child's own pid) claim its run.

### `heartbeat(run_id)`
- Sets `heartbeat_at = now` if the run is still `running`.

### `record_company(run_id, row)`
- **What it does:** the checkpoint for one finished company. In one transaction:
  - `companies`: `adapter_tag`, `status`, `error`, `last_note`, `last_run_at = now`; `last_success_at = now` if `OK`.
  - `scrape_runs`: `companies_attempted += 1`; for `OK` also `companies_ok`, `jobs_seen`, `jobs_new`, `jobs_updated`, `jobs_closed`; otherwise `companies_failed += 1`.
  - `run_errors`: for non-OK, a row `"<STATUS>: <error>"` with the company's API endpoint or careers URL.
  - `company_runs`: the row built by `run_history.rows_from_results`.
  - `heartbeat_at = now` (finishing a company is also a sign of life).
- **Inputs:** the run id and the result dict from `scrape.run_company`.
- **Notes:** `NO_ADAPTER` rows return immediately: the company was not attempted, so neither its status nor its history change. The company is found by `company_id`, or by name if the id is missing. If the run or company no longer exists nothing is written.

### `finish(run_id, status, error=None)`
- **What it does:** closes a run: sets `status` and `finished_at`, and adds a `run_errors` row if an error message is given (cut to 1000 characters).
- **Notes:** only a run still marked `running` changes. So if a person cancelled the run and the process then stops, the run stays `cancelled` ("a cancel wins over a stop").

### `mark_orphans(session) -> list[int]`
- **What it does:** finds `running` scrape runs whose process is gone (`not is_alive`), marks them `interrupted` with `finished_at = now`, and adds an explanatory `run_errors` row.
- **Returns:** their ids. Commits the session.

### `resume_targets(session) -> list[ScrapeRun]`
- **What it does:** lists runs worth resuming automatically, newest first: kind `scrape`, status `interrupted`, has a `planned` list, `resume_count < 5`, and started within the last 48 hours.
- **Notes:** `failed` runs are not included; they are only resumed by hand.

### `reserve_for_resume(session, run_id, pid)`
- **What it does:** called by the launcher right after it spawns a resume child: increments `resume_count` and marks the run `running` with the child's pid, this host and a fresh heartbeat, so that a second recovery tick cannot launch the same run again before the child has claimed it.

## Data in and out

- **`scrape_runs`:** `status`, `finished_at`, `planned`, `options`, `pid`, `host`, `heartbeat_at`, `resume_count`, and the counters `companies_attempted/ok/failed`, `jobs_seen/new/updated/closed`.
- **`company_runs`:** one row per attempted company per run (insert); read to find finished companies.
- **`companies`:** `adapter_tag`, `status`, `error`, `last_note`, `last_run_at`, `last_success_at`.
- **`run_errors`:** inserted for failed companies and for stop/crash/abort reasons.
- No network, no files.

## Gotchas and limits

- The company that was in flight when a run died is scraped again from the start. Its jobs upsert onto the same rows, and the on-disk HTTP cache in [crawl/polite.py](crawl/polite.md) makes repeat requests cheap.
- On the same machine the pid is trusted over the heartbeat (so a sleeping laptop is not mistaken for a crash). The command-line check guards against a pid reused by another program after a reboot; in the unlikely case that it was reused by *another* jobhunt scrape worker, the dead run is only noticed once that worker ends.
- Runs older than 48 hours, runs resumed 5 times, and `failed` runs need a person: `make resume RUN=ID` or `POST /runs/{id}/resume`.
- Only `kind == "scrape"` runs take part; `discover` and `import` runs are never marked orphaned or resumed.
