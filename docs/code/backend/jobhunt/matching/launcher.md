# `backend/jobhunt/matching/launcher.py`

**Source:** [launcher.py](../../../../../backend/jobhunt/matching/launcher.py)
**In one sentence:** Creates a match run and starts `python -m jobhunt.matching --run <id>` as a child process, allows only one match at a time, and marks runs whose process died as `failed` with error `interrupted`.

## What it does

A run embeds thousands of texts on the CPU, so it does not run inside the API process. The API calls `start`, which records the run and launches a **child process**. This follows the same pattern as the scrape launcher, [api/launcher.py](../api/launcher.md):

- The child runs in its own process session (`start_new_session=True`), so restarting the API, including the dev server's auto-reload, does not stop it.
- Its stdout and stderr go to `data/logs/match-<id>.log` (appended; the folder is created if missing).
- Its pid is stored in `match_runs.pid`.

**One match at a time, for any resume.** Two runs would compete for the CPU while embedding. `start` refuses with `AlreadyRunning` while another run is `queued` or `running` and its process is alive. The whole of `start` runs under a thread lock, so two requests at the same moment cannot both pass the check.

**Recovery, not resume.** Unlike scrapes, a dead match run is never restarted on its own. It is marked `failed` with error `interrupted`, and the user starts a new run; the vectors already stored make the retry fast. This happens in three places:

1. once at API start-up ([main.py](../main.md) calls `recover`, whatever `auto_resume` is set to);
2. every minute on the scheduler tick, only when `auto_resume` is on ([api/scheduler.py](../api/scheduler.md) calls `recover`);
3. whenever the API reads a run, so the page never waits on a dead run ([api/matches.py](../api/matches.md) calls `check` in `GET /matches/{run_id}`, `GET /resumes/{id}/matches` and the `POST` response).

**Is the process alive?** `is_alive(run)` answers in this order:

1. The run's child was started by **this** API process (it is in `_procs`): alive while `Popen.poll()` returns `None`. `poll()` also collects a child that has ended, so it never lingers as a zombie process that would still look alive. Ended handles are removed.
2. Else, if `pid` is stored (for example after an API restart, when `_procs` is empty): [`checkpoint._pid_alive(pid, "jobhunt.matching")`](../checkpoint.md), which asks the operating system whether the pid exists and whether its command line contains `jobhunt.matching` (so a pid reused by another program after a reboot does not count).
3. Else (the row was inserted but `Popen` has not returned yet): alive if the row was created less than 1 minute ago (`STARTUP_GRACE`).

## Where it fits

- **Called by:** [api/matches.py](../api/matches.md) (`start`, `active_run`, `check`, `AlreadyRunning`), [main.py](../main.md) and [api/scheduler.py](../api/scheduler.md) (`recover`).
- **Starts:** [\_\_main\_\_.py](__main__.md) as `[sys.executable, "-m", "jobhunt.matching", "--run", <id>]`, working directory `backend/`, stdin closed.
- **Depends on:** [config.py](config.md) (`load_config`, `LoadedConfig`), [checkpoint.py](../checkpoint.md) (`_pid_alive`), [models.py](../models.md), [settings.py](../settings.md) (`REPO_ROOT`, `data_dir`), [util.py](../util.md) (`utcnow`).
- **DB tables:** `match_runs` (insert, read, update), `match_configs` (insert if new), `resume_profiles` (read).
- **Files:** creates and appends to `data/logs/match-<id>.log`; reads `scoring.yaml` through `load_config`.

## Functions and classes

### Constants and module state
- `MODULE = "jobhunt.matching"`: the module the child runs, and the text `_pid_alive` looks for in its command line.
- `STARTUP_GRACE = 1 minute`.
- `_lock`: a thread lock around `start`.
- `_procs`: `{run id: Popen}` for children started by this API process. In memory only; empty after an API restart, when the stored `pid` takes over.

### `class AlreadyRunning(Exception)`
- Carries the running run (`.run`). Its message is one sentence: `a match is already running: resume <id>, run <id> (<stage or status>)`; the status (`queued`) is shown while `stage` is still null. [api/matches.py](../api/matches.md) returns it as a 409.

### `log_path(run_id) -> Path`
- `<data_dir>/logs/match-<run_id>.log`.

### `is_alive(run) -> bool`
- The three checks above. Assumes the run is `queued` or `running`; it does not look at the status.

### `active_run(session) -> MatchRun | None`
- **What it does:** the newest `queued`/`running` run whose process is alive, or `None`.
- **Details:** first drops ended children from `_procs`. Reads the rows with `populate_existing`, so rows already in the session are refreshed from the database: the child changes them (stage, status) from another process. A run that the child has already set to `ok` or `failed` does not count, even if the child has not exited yet.

### `_reason(session, resume_id, day, config_hash) -> str`
- `config_change` when the latest earlier `ok` run of this resume on the same `match_day` used a different config hash; otherwise `manual` (also when there is no earlier `ok` run that day). Failed, queued and running runs are ignored.

### `_save_config(session, loaded)`
- Adds a `match_configs` row (hash, body, raw text, `created_at`) if the hash is not stored yet.

### `start(session, resume_id) -> MatchRun`
- **What it does**, under `_lock`:
  1. `load_config()`; a bad `scoring.yaml` raises `ConfigError` and no run is created.
  2. Busy check: `active_run`; raises `AlreadyRunning` if there is one.
  3. Loads the resume (`ValueError` if missing; the API checks this, and that the resume is extracted, before calling).
  4. Saves the config row if new, works out `reason`, and inserts the run: `status = queued`, `match_day = date.today()` (the backend machine's local date), `config_hash`, `embedding_model` (from the config), the resume's `schema_version` and `extracted_at`, `created_at`. Commits.
  5. Launches the child, records it in `_procs`, stores `pid`, commits.
- **Returns:** the new run.
- **Raises:** `ConfigError`, `AlreadyRunning`, `ValueError`.

### `recover(session) -> int`
- **What it does:** every `queued`/`running` run (rows re-read with `populate_existing`) for which `is_alive` is false is marked `failed`, `error = interrupted`, `finished_at = now`, `stage = null`.
- **Returns:** how many runs it marked.

### `check(session, run) -> MatchRun`
- **What it does:** the same as `recover`, for one run: if it is `queued`/`running` and not alive, mark it `failed` / `interrupted` and commit.
- **Returns:** the run.

### `_mark_interrupted(run)`
- Sets `status = failed`, `error = interrupted`, `finished_at = now`, `stage = null` (no commit).

## What happens when…

- **…the API restarts while a run is going:** the child keeps running. `_procs` is empty in the new API process, so `is_alive` uses the stored pid and `_pid_alive`. When the child finishes it sets the run `ok` itself.
- **…the child is killed with `kill -9` or crashes hard:** the row stays `running`. The next `recover` or `check` sees no process with that pid running `jobhunt.matching` and marks it `failed` / `interrupted`.
- **…the child gets SIGTERM:** it marks its own run `failed` / `stopped (SIGTERM)` before exiting (see [\_\_main\_\_.py](__main__.md)); recovery then has nothing to do. There is no API endpoint to stop a match run.
- **…the machine sleeps:** the child is frozen, not dead; its pid still exists, so it is not marked interrupted. It continues on wake.

## Gotchas and limits

- `is_alive` trusts the pid without checking the host (match runs store no host). One database must therefore not be used by two backends on different machines or containers at once (for example Docker and a local backend both using `./data`): one would mark the other's runs `interrupted`.
- The busy check covers match runs only; a match can run while scrapes are running. Both write to `jobhunt.db`, which relies on SQLite's WAL mode and busy timeout (see [db.py](../db.md)).
- A run that died is never retried automatically.
