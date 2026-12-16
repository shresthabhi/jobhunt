# `backend/jobhunt/matching/__main__.py`

**Source:** [\_\_main\_\_.py](../../../../../backend/jobhunt/matching/__main__.py)
**In one sentence:** The command `python -m jobhunt.matching --run <id>`: runs one queued match run in the current process and exits with a code that says how it ended.

## What it does

[launcher.py](launcher.md) starts this command as a child process for each new run. It can also be run by hand from `backend/` for a run that is still `queued` (for example to watch the log in a terminal).

1. Reads `--run RUN_ID` (required; the `match_runs.id`).
2. Sets up logging to stdout/stderr at INFO level. It writes no log file itself: the launcher points the child's stdout and stderr at `data/logs/match-<id>.log`.
3. Installs a SIGTERM handler that calls `sys.exit(143)`. `sys.exit` raises `SystemExit`, which unwinds through the handler in `run.execute`, so the run is marked `failed` with error `stopped (SIGTERM)` before the process ends. This is the same pattern `jobhunt.scrape` uses.
4. Calls [`run.execute(run_id)`](run.md).

## Exit codes

| Code | When | The run row |
|---|---|---|
| 0 | the run ended `ok` | `ok`, with counts |
| 0 | the run does not exist or is not `queued` (`run.Skipped`; for example recovery already marked it `failed`) | not changed; a warning is logged |
| 1 | an error in steps 1 to 9 | `failed`, `error` = the exception text (already logged with a traceback by `run.execute`) |
| 143 | SIGTERM (for example `kill <pid>`) | `failed`, `error` = `stopped (SIGTERM)` |
| 130 (as a shell reports it) | Ctrl-C when run by hand | `failed`, `error` = `stopped (Ctrl-C)`; `KeyboardInterrupt` is not caught here, so Python prints a traceback |

## What happens when…

- **…the process is stopped with SIGTERM:** the handler raises `SystemExit(143)`; `run.execute` rolls back any open transaction, marks the run `failed` / `stopped (SIGTERM)`, commits, and re-raises, so the exit code is 143. Stage updates committed earlier stay, and vectors already embedded stay in `data/embeddings.db`.
- **…it is killed with `kill -9`, crashes hard, or the machine loses power:** no Python code runs, so the row stays `queued` or `running`. The next recovery ([launcher.recover](launcher.md) at API start-up, on the scheduler tick, or [launcher.check](launcher.md) when the run page asks) sees that no process is working on it and marks it `failed` with error `interrupted`. Nothing restarts it: the user starts a new run.
- **…the API restarts while it runs:** nothing; the child runs in its own process session and keeps going.

## Where it fits

- **Started by:** [launcher.py](launcher.md) `start` (`[sys.executable, "-m", "jobhunt.matching", "--run", id]`, working directory `backend/`).
- **Depends on:** [run.py](run.md) (`execute`, `Skipped`).

## Functions and classes

### `main() -> int`
- **What it does:** parses arguments, sets up logging and the SIGTERM handler, calls `run.execute`.
- **Returns:** 0 on `ok` or `Skipped`, 1 on any other `Exception`. `SystemExit` and `KeyboardInterrupt` pass through it (they are not `Exception`s), which is what gives codes 143 and 130.
