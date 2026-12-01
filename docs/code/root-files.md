# Root and build files

**Sources:** [Makefile](../../Makefile) · [config.yaml](../../config.yaml) · [.env.example](../../.env.example) ·
[docker-compose.yml](../../docker-compose.yml) · [backend/Dockerfile](../../backend/Dockerfile) ·
[backend/pyproject.toml](../../backend/pyproject.toml) · [.claude/launch.json](../../.claude/launch.json) ·
[backend/jobhunt/settings.py](../../backend/jobhunt/settings.py) (for the settings list) ·
[career_job_monitor.py](../../career_job_monitor.py)

**In one sentence:** how the project is installed, configured, started and containerised: the make
commands, the two configuration layers (`config.yaml` for behaviour, `.env` for runtime settings),
and the Docker setup.

## Two configuration layers

| Layer | File | Holds | Read by |
|---|---|---|---|
| Behaviour | `config.yaml` (repo root) | Job filters for the "match my profile" search, the scrape schedule window, which countries to fetch, crawl politeness knobs. Edited freely; no code changes. | `load_user_config()` in `settings.py`, which re-reads the file on every call, so most edits apply without a restart. |
| Runtime settings | `.env` (copy of `.env.example`) | Database URL, paths, User-Agent, HTTP delay/timeout, scheduler on/off, ports. Secrets belong here, never in code. | `Settings` in `settings.py` (pydantic-settings), read once per process (cached), so changes need a restart. |

---

## Makefile

Run from the repo root. `BACKEND` is shorthand for `cd backend && uv run` (uv runs a command inside
the backend's Python environment). Extra arguments go in `ARGS`, e.g.
`make scrape ARGS="--company Razorpay"`.

At the top, `UVICORN_PORT` is set from the environment if present, else parsed from `.env`
(`UVICORN_PORT=<digits>`), else 8427, and then **exported**, so uvicorn (which reads `UVICORN_PORT`
itself) and the frontend dev proxy ([vite.config.md](frontend/vite.config.md)) see the same port. Port
8000 is avoided because another local project uses it.

| Target | Runs | What it does |
|---|---|---|
| `setup` | `uv sync`; `playwright install chromium`; `npm install` (frontend); copy `.env.example` → `.env` if missing; `mkdir -p data/discovery data/jobs data/cache`; then `make migrate seed` | One-time install of everything. |
| `migrate` | `alembic upgrade head` | Bring the database schema up to date ([alembic/README.md](backend/alembic/README.md)). |
| `seed` | `python -m jobhunt.seed` | Load `JOBHUNT_INPUT_CSV` (default `data/input/companies.csv`) into the `companies` table. Idempotent: existing companies are not overwritten. |
| `discover` | `python -m jobhunt.discover $(ARGS)` | Visit each careers site (headless Chromium) to detect its ATS and API; writes `data/discovery/`. Options include `--company`, `--status`, `--limit`, `--concurrency`, `--refresh`, `--report-only`. |
| `scrape` | `python -m jobhunt.scrape $(ARGS)` | Run adapters and store jobs. Options include `--company` (repeatable), `--adapter`, `--concurrency` (default 8), `--cache-ttl` (default 3600 s), `--exact`, `--scope`, `--batch I/N`, `--resume RUN_ID`. Logs to `data/scrape/scrape.log`. |
| `resume` | `python -m jobhunt.scrape --resume $(RUN)` | Continue an interrupted or failed run with only the companies it had not finished: `make resume RUN=123`. |
| `import` | `python -m jobhunt.manual_import --company "$(COMPANY)" $(FILES)` | Import jobs from HAR captures or saved JSON for a site that blocks automated access (Darwinbox): `make import COMPANY="Tata 1mg" FILES=~/Downloads/1mg.har`. |
| `backend` | `uvicorn jobhunt.main:app --reload` | API on `http://localhost:$UVICORN_PORT` (8427), auto-reload on code changes; interactive docs at `/docs`. |
| `frontend` | `npm run dev` (in `frontend/`) | Admin console on `http://localhost:5180` ([frontend/README.md](frontend/README.md)). |
| `dev` | `make -j2 backend frontend` | Both at once. |
| `test` | `pytest`; then `npm run build` (frontend) | Backend tests ([tests/README.md](backend/tests/README.md)) and a frontend type-check/build. |
| `lint` | `ruff check .`; `ruff format --check .` | Lint and check formatting (backend only). |
| `fmt` | `ruff check --fix .`; `ruff format .` | Auto-fix and format (backend only). |

---

## config.yaml

Every key, its value in the repo, and what reads it. "Default" is what the code uses if the key is
missing.

### `filters` — used only by "Match my profile" (`GET /jobs?profile=true`)
Read by `_profile_clauses()` in `backend/jobhunt/api/query.py` ([query.md](backend/jobhunt/api/query.md)).

| Key | Value | Effect |
|---|---|---|
| `target_keywords` | `["backend", "python", "data engineer", "machine learning"]` | Job title must contain at least one (full-text match on the title in SQLite, `ILIKE` otherwise). |
| `exclude_keywords` | `["sales", "intern"]` | Title must not contain any (jobs with no title are kept). |
| `locations` | `["Bengaluru", "Bangalore", "Hyderabad", "Pune", "Remote"]` | Job must match one: city equals it (case-insensitive) or raw location contains it. `"Remote"` means `workplace_type = remote`. |
| `remote_ok` | `true` | Also accept remote jobs as a location match. |
| `min_experience_years` | `0` | Drop jobs whose stated maximum is below this. 0 (or missing) means no lower bound. |
| `max_experience_years` | `null` | Drop jobs whose stated minimum is above this; `null` = no upper bound. Jobs that do not state experience are always kept. |

### `schedule` — the automatic daytime scrape queue
Read by `backend/jobhunt/api/scheduler.py` ([scheduler.md](backend/jobhunt/api/scheduler.md)); the
queue order comes from [planner.md](backend/jobhunt/planner.md). Only active when
`JOBHUNT_SCHEDULER_ENABLED=true`.

| Key | Value | Default | Effect |
|---|---|---|---|
| `timezone` | `"America/New_York"` | `UTC` | Timezone of the window. Also defines "a day" on the Scrape health page. |
| `window_start` | `"09:00"` | none (required) | Queue start time (24h). Without start and end, the scheduler logs a warning and does not queue. |
| `window_end` | `"18:00"` | none (required) | Queue end; must be after start on the same day. Soft: a running chunk finishes, the rest carries over to the next day. |
| `chunk_minutes` | `10` | 10 | Estimated wall-clock minutes of work per chunk, from past run times. |
| `chunk_max_companies` | `25` | 25 | Upper limit of companies per chunk. |

Chunks run in two lanes side by side: "slow" (companies whose typical run takes 2 minutes or more, or
that use the Workday or generic-browser adapters) and "fast" (the rest), at 4 and 8 companies at a
time respectively.

### `scrape`

| Key | Value | Effect |
|---|---|---|
| `countries` | `["India"]` | Adapters that can filter by country only fetch jobs in these countries. In code this is read by the Workday, Eightfold, Oracle HCM, Phenom and SuccessFactors adapters. Empty list = everything. (The file's comment also mentions "some custom APIs"; no custom adapter reads this key in the current code.) |

### `crawl`

| Key | Value | Default | Read? | Effect |
|---|---|---|---|---|
| `respect_robots_txt` | `false` | `true` | yes (`settings.respect_robots_txt()`) | `true` = fetch robots.txt and skip disallowed URLs; `false` = robots.txt is not fetched. |
| `per_domain_delay_seconds` | `1.0` | — | **no** | Not read from config.yaml. The delay actually used is the `.env` setting `JOBHUNT_PER_DOMAIN_DELAY_SECONDS` (default 1.0). |
| `detail_cache_hours` | `72` | 72 | yes (`crawl/polite.py`) | How long a job's detail page is reused from the HTTP cache (`data/cache/http/`). Never shorter than the listing cache TTL. |
| `host_cooldown_minutes` | `30` | 30 | yes (`crawl/cooldowns.py`) | After a 429/503, the scheduler leaves that host alone at least this long (`data/scrape/host_cooldowns.json`). |
| `max_retries` | `3` | — | **no** | Not read from config.yaml. Retries come from `PoliteClient(max_retries=3)`'s default. |

---

## Environment variables (`.env` and `settings.py`)

`settings.py` reads, in increasing priority: `<repo>/.env`, then `<repo>/backend/.env`, then real
environment variables. All backend settings use the prefix `JOBHUNT_`; unknown variables are ignored.

| Variable | Default in `settings.py` | In `.env.example` | Meaning |
|---|---|---|---|
| `JOBHUNT_DATABASE_URL` | `sqlite:///<repo>/data/jobhunt.db` | commented out | SQLAlchemy database URL. Postgres works with a driver installed (e.g. `postgresql+psycopg://…`); full-text search is SQLite-only. |
| `JOBHUNT_DATA_DIR` | `<repo>/data` | — | Root for job folders (`jobs/`), HTTP cache (`cache/`), discovery output, scrape logs and live snapshots (`scrape/`). |
| `JOBHUNT_INPUT_CSV` | `<repo>/data/input/companies.csv` | — | Company list loaded by `make seed` and read by discovery. |
| `JOBHUNT_CONFIG_FILE` | `<repo>/config.yaml` | — | Path to the behaviour file above. |
| `JOBHUNT_USER_AGENT` | `jobhunt-personal/0.1 (+personal job-search tool)` | same | Sent on every request; browser (Playwright) pages send a Chrome prefix followed by this. Make it identify you. |
| `JOBHUNT_PER_DOMAIN_DELAY_SECONDS` | `1.0` | `1.0` | Minimum gap between requests to one site (Workday's shared hosts get 3 s, set in code). |
| `JOBHUNT_HTTP_TIMEOUT_SECONDS` | `30.0` | `30` | Per-request timeout. |
| `JOBHUNT_CORS_ORIGINS` | `["http://localhost:5180", "http://localhost:5173"]` | — | Browser origins allowed to call the API directly (a JSON list if set). The console uses the `/api` proxy, so it does not depend on this. |
| `JOBHUNT_SCHEDULER_ENABLED` | `false` | `true` | Run the daytime scrape queue from `config.yaml` `schedule` while the API is running. |
| `JOBHUNT_AUTO_RESUME` | `true` | `true` | While the API runs, a once-a-minute check resumes scrape runs that stopped or crashed ([checkpoint.md](backend/jobhunt/checkpoint.md), `api/launcher.recover()`). |

Other variables (not `JOBHUNT_`):

| Variable | Default | Used by |
|---|---|---|
| `UVICORN_PORT` | `8427` (`.env.example`, Makefile fallback) | uvicorn's own setting for the API port; the Makefile and the frontend proxy read the same value. |
| `FRONTEND_PORT` | `5180` | Vite dev server port ([vite.config.md](frontend/vite.config.md)). |
| `VITE_BACKEND_URL` | unset (`http://localhost:$UVICORN_PORT`) | Overrides where the frontend proxy sends `/api` requests (Docker sets `http://backend:8000`). |

The tests set `JOBHUNT_DATABASE_URL` and `JOBHUNT_DATA_DIR` to a temp folder ([tests/README.md](backend/tests/README.md)).

---

## Docker

`docker compose up --build` starts two containers.

**`backend`** (built from [backend/Dockerfile](../../backend/Dockerfile)):
- Base `python:3.12-slim`, with `uv` 0.13.8 copied in from its official image.
- Installs dependencies from `pyproject.toml` + `uv.lock` first (a separate layer, so code edits do
  not reinstall everything), then Playwright's Chromium with its system libraries, then copies the code.
- On every start: `alembic upgrade head`, then `python -m jobhunt.seed`, then uvicorn on
  `0.0.0.0:8000` (no auto-reload). The explicit `--port 8000` wins over `UVICORN_PORT` from `.env`.
- Compose loads `.env` and overrides paths for the container: `JOBHUNT_DATABASE_URL=sqlite:////app/data/jobhunt.db`,
  `JOBHUNT_DATA_DIR=/app/data`, `JOBHUNT_INPUT_CSV=/app/data/input/companies.csv`,
  `JOBHUNT_CONFIG_FILE=/app/config.yaml`.
- Mounts `./data` at `/app/data` (database, job folders, caches persist on the host) and `config.yaml`
  read-only. Published on host port 8000.

**`frontend`** (built from `frontend/Dockerfile`: `node:22-slim`, `npm ci`, `npm run dev`):
- `VITE_BACKEND_URL=http://backend:8000`, so the dev proxy reaches the backend by its compose
  service name. Published on port 5180. Starts after `backend`.

Note the port difference: locally the API is on 8427, in Docker on 8000.

---

## backend/pyproject.toml

The backend's Python project file.

- **Project:** `jobhunt-backend` 0.1.0, Python ≥ 3.12, built with `uv_build`, package `jobhunt`
  at the backend root.
- **Runtime dependencies:** `fastapi` + `uvicorn[standard]` (API server), `sqlalchemy` + `alembic`
  (database and migrations), `pydantic` + `pydantic-settings` + `python-dotenv` (data models and
  settings), `httpx` + `truststore` (HTTP client using the system's certificate store), `playwright`
  (headless browser for JavaScript-heavy sites), `selectolax` + `beautifulsoup4` (HTML parsing),
  `protego` (robots.txt parsing), `apscheduler` (the in-process scheduler), `pyyaml` (config.yaml).
- **Dev group:** `pytest`, `respx` (HTTP mocking), `ruff`.
- **pytest:** `testpaths = ["tests"]`, quiet output.
- **ruff:** line length 100, target Python 3.12, `alembic/versions` excluded; rule sets E, F, I
  (import order), B (bugbear), UP (pyupgrade), SIM (simplify); E501 ignored (formatter handles
  length); FastAPI's `Depends`/`Query`/`Body` allowed as default arguments.

---

## .claude/launch.json

Configuration for Claude Code's preview pane: two named dev servers, `backend` (`make backend`,
port 8427) and `frontend` (`make frontend`, port 5180). The ports are written in literally, so if
`UVICORN_PORT` or `FRONTEND_PORT` is changed, this file needs the same change.

---

## career_job_monitor.py (legacy, kept for reference)

**Source:** [career_job_monitor.py](../../career_job_monitor.py) (untracked in git, about 1,400 lines)

An older, single-file scraper the author wrote before this project, kept only as reference. It is
not imported or run by anything in the repo, and it would not run here as-is: its database and CSV
paths are hard-coded to a different machine's home directory.

What it did, in short:
- Read company careers URLs from a CSV into its own SQLite database (tables `career_companies`,
  `career_job_postings`, `career_scrape_runs`, `career_applications`).
- Guessed each portal's provider from the URL and page (Greenhouse, Lever, Ashby, Workable, Workday,
  SmartRecruiters, Oracle, Eightfold, Jibe, Amazon, Google, Capital One, or a generic HTML scan) and
  fetched jobs with `requests`, 8 threads in parallel, capping big boards at a few hundred jobs per scan.
- Matched titles and locations against hard-coded regular expressions for one person's target roles
  (product, analytics, consulting), and printed new matches as a chat-ready message, marking them as
  notified.
- Commands: `init` (import CSV), `scan` (`--limit`, `--bootstrap`, `--dry-run`, `--workers`),
  `report` (status summary), `mark-applied` (personal application tracking).

The current backend replaces all of this with discovery, per-platform adapters, no job caps,
polite crawling, normalised storage, and no personal matching or tracking.
