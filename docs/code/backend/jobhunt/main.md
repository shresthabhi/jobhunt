# `backend/jobhunt/main.py`

**Source:** [main.py](../../../../backend/jobhunt/main.py)
**In one sentence:** Builds the FastAPI web application: plugs in all API routes, allows the frontend to call it, starts the background scheduler, and offers a `/health` check.

## What it does

FastAPI is the Python web framework that serves the HTTP API. This file creates the `app` object that the web server (`uvicorn`, started by `make backend`) runs. Its docstring points to `http://localhost:8427/docs` for the interactive API page.

On start-up (the *lifespan* hook) it first marks match runs whose process died while the API was down as `failed` with error `interrupted` (`matching.launcher.recover`, see [matching/launcher.py](matching/launcher.md)). This runs whatever `JOBHUNT_AUTO_RESUME` is set to, because it only marks rows and never starts a process; an error in it is logged and does not stop start-up. Then it starts the one-minute background tick in [api/scheduler.py](api/scheduler.md): the daytime scrape queue if `JOBHUNT_SCHEDULER_ENABLED` is true, and automatic resume of dead scrape runs if `JOBHUNT_AUTO_RESUME` is true (the default). On shutdown it stops that tick. Running scrapes are separate processes and keep going (see [checkpoint.py](checkpoint.md)).

It adds CORS (cross-origin resource sharing: the browser rule that decides which web pages may call this API) for the origins in `cors_origins`, so the React admin console can call it.

## Where it fits

- **Routers included:** [api/jobs.py](api/jobs.md), [api/feed.py](api/feed.md), [api/admin.py](api/admin.md), [api/analytics.py](api/analytics.md), [api/scrape_health.py](api/scrape_health.md), [api/resumes.py](api/resumes.md), [api/matches.py](api/matches.md).
- **Depends on:** [settings.py](settings.md), [db.py](db.md) `get_session` and `SessionLocal`, [models.py](models.md), [matching/launcher.py](matching/launcher.md) (`recover`).
- **DB tables:** `companies`, `jobs` (counts for `/health`); `match_runs` (start-up recovery).

## Functions and classes

### `lifespan(app)`
- Opens a session and calls `match_launcher.recover` (errors are logged, never raised), then starts `scheduler.start(queue=settings.scheduler_enabled, recovery=settings.auto_resume)`; on exit calls `scheduler.stop()`. Running match and scrape processes are not stopped on exit.

### `app`
- `FastAPI(title="jobhunt", version="0.1.0")` with CORS (all methods and headers) and seven routers: jobs, feed, admin, analytics, scrape health, resumes, matches.

### `GET /health -> dict`
- Returns `{"status": "ok", "companies": <count>, "jobs": <count>, "active_jobs": <count of is_active jobs>}`.
- **Side effects:** three `COUNT` queries.
