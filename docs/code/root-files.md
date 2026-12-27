# Root and build files

**Sources:** [Makefile](../../Makefile) · [config.yaml](../../config.yaml) · [scoring.yaml](../../scoring.yaml) · [.env.example](../../.env.example) ·
[docker-compose.yml](../../docker-compose.yml) · [backend/Dockerfile](../../backend/Dockerfile) ·
[backend/pyproject.toml](../../backend/pyproject.toml) · [.claude/launch.json](../../.claude/launch.json) ·
[backend/jobhunt/settings.py](../../backend/jobhunt/settings.py) (for the settings list) ·
[career_job_monitor.py](../../career_job_monitor.py)

**In one sentence:** how the project is installed, configured, started and containerised: the make
commands, the configuration layers (`config.yaml` for scraping behaviour, `scoring.yaml` for job
matching, `.env` for runtime settings), and the Docker setup.

## Configuration layers

| Layer | File | Holds | Read by |
|---|---|---|---|
| Behaviour | `config.yaml` (repo root) | Job filters for the "match my profile" search, the scrape schedule window, which countries to fetch, crawl politeness knobs. Edited freely; no code changes. | `load_user_config()` in `settings.py`, which re-reads the file on every call, so most edits apply without a restart. |
| Job matching | `scoring.yaml` (repo root) | Every number and word list used to score jobs against a resume: weights, tier bars, title and requirements rules, the skill dictionary, the embedding model. Edited by hand. | `load_config()` in `matching/config.py`, at the start of every match run (no cache, no restart). Each run stores a copy ([below](#scoringyaml)). |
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

`FRONTEND_PORT` is set the same way (environment, else `FRONTEND_PORT=<digits>` in `.env`, else
5180) and exported, so the Vite dev server ([vite.config.md](frontend/vite.config.md)) listens on it.
Both ports can also be given on the command line (`make frontend FRONTEND_PORT=5190`), which lets a
second checkout, such as a git worktree, run beside this one on its own ports.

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

## scoring.yaml

The scoring config for job matching ([system-design.md §5](../system-design.md#5-job-matching)).
It is separate from `config.yaml` because it changes often while tuning and every match run
records it. Its path is `JOBHUNT_SCORING_CONFIG_FILE`.

- **Read** by `load_config()` in `backend/jobhunt/matching/config.py`
  ([config.md](backend/jobhunt/matching/config.md)) at the start of every run, so an edit applies
  to the next run without a restart.
- **Checked** strictly before a run is created: every key must be present (there are no
  defaults), unknown keys are rejected, scores must be in 0–1, the four weights must add up to
  1, each `rescale` needs `low < high`, tier A's bars must not be below tier B's,
  `half_at_days` must be after `full_days`, an alias may name only one skill, and every pattern
  must compile. A problem stops the start with a 400 whose message names the key, for
  example `weights: must add up to 1, got 1.1`. `GET /scoring-config` runs the same check.
- **Recorded:** the checked config is hashed (SHA-256 of its canonical JSON) and stored once per
  distinct content in `match_configs`, with the file's raw text and comments. Each run points at
  that hash, so old runs keep showing the numbers they used.
- The file's own comments explain each key. All regex patterns are matched ignoring case.

| Section | Holds |
|---|---|
| `version` | Shape of the file; bumped when keys change |
| `embedding` | `model` (`BAAI/bge-small-en-v1.5`; changing it embeds everything again, vectors are stored per model) `requirements_max_chars` (2800: a job's requirements text is cut to this before embedding) and `experience_max_chars` (1200: each resume experience entry is cut to this before embedding) |
| `weights` | The four weights of the final score: title 0.35, requirements 0.35, experience 0.20, recency 0.10 |
| `tiers` | Minimum title, requirements and experience scores for tiers A and B; anything else is C |
| `shortlist` | `min_title_score` (0.40): jobs below it are not scored further or stored |
| `title` | Word-overlap vs embedding blend, cosine `rescale` cut-offs, weights for the resume's target roles and past titles, and the normalisation rules: bracket and token patterns, spelling merges, abbreviations, level words, noise words |
| `requirements` | Keyword vs embedding blend (0.7), `min_skill_count` (3), cosine `rescale`, the heading patterns that cut the requirements section out of a description (and `fallback_chars` when none is found), evidence weights (used in a job 1.0, in a project 0.8, only listed 0.5), case-sensitive aliases, and the skill dictionary (skill name → aliases, about 90 skills) |
| `recency` | `full_days`, `half_at_days`, `old_score`: the score by job age |
| `experience` | Penalties for being under or over a job's years band, the neutral score for an unknown band, confidence per band source, years per title level word, resume years by seniority when the resume has no computed years, the similar-titles cut-off (`min_cosine` 0.85, `neighbours` 10), and the patterns that read years from a description |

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
| `JOBHUNT_AUTO_RESUME` | `true` | `true` | While the API runs, a once-a-minute check resumes scrape runs that stopped or crashed ([checkpoint.md](backend/jobhunt/checkpoint.md), `api/launcher.recover()`). The same check marks dead match runs failed; at API start-up that is done regardless of this setting. |
| `JOBHUNT_SCORING_CONFIG_FILE` | `<repo>/scoring.yaml` | — | Path to the job-matching config above. |
| `JOBHUNT_EMBEDDINGS_DB` | `<repo>/data/embeddings.db` | — | The vector store used by matching (sqlite-vec). Safe to delete: the next match run embeds again. |
| `JOBHUNT_FASTEMBED_CACHE` | `~/.cache/fastembed` | — | Where the embedding model's files (about 64 MB) are downloaded on first use. |

Other variables (not `JOBHUNT_`):

| Variable | Default | Used by |
|---|---|---|
| `UVICORN_PORT` | `8427` (`.env.example`, Makefile fallback) | uvicorn's own setting for the API port; the Makefile and the frontend proxy read the same value. |
| `FRONTEND_PORT` | `5180` | Vite dev server port ([vite.config.md](frontend/vite.config.md)). |
| `VITE_BACKEND_URL` | unset (`http://localhost:$UVICORN_PORT`) | Overrides where the frontend proxy sends `/api` requests. Docker doesn't use it: nginx forwards `/api` there. |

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
  `JOBHUNT_CONFIG_FILE=/app/config.yaml`, `JOBHUNT_SCORING_CONFIG_FILE=/app/scoring.yaml`, and
  `JOBHUNT_FASTEMBED_CACHE=/app/data/fastembed` (the embedding model is kept in `./data`, so it
  downloads once, not on every new container). `JOBHUNT_EMBEDDINGS_DB` keeps its default, which
  is `/app/data/embeddings.db` in the container.
- `TZ=America/New_York`, as in `config.yaml` (`schedule.timezone`): log times, match days and
  "posted in the last N days" use the local date. Containers otherwise run on UTC.
- Mounts `./data` at `/app/data` (database, vectors, job folders, caches persist on the host),
  and `config.yaml` and `scoring.yaml` read-only. Published on `127.0.0.1:8000` only.
- `shm_size: 1gb`, because Chromium crashes on Docker's default 64 MB of shared memory.

**`frontend`** (built from `frontend/Dockerfile`: `npm run build` in `node:22-slim`, then the result
is copied into `nginx:1-alpine`):
- `frontend/nginx.conf` serves the built console, compressed, and passes `/api/…` to the backend by
  its compose service name. Published on `127.0.0.1:5180`. Starts after `backend`.
- It is a production build (about 0.14 MB to download, against 6.9 MB from the Vite dev server), so
  a code change needs `docker compose up -d --build`.

Both containers restart after a crash or a reboot (`restart: unless-stopped`), run under a small
init process that cleans up finished child processes, and keep at most 50 MB of logs each.

Both ports are bound to `127.0.0.1`: there is no login yet, and ports published by Docker bypass
ufw. To open the console on a server, tunnel to it: `ssh -L 5180:localhost:5180 <server>`.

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
  `protego` (robots.txt parsing), `apscheduler` (the in-process scheduler), `pyyaml` (config.yaml
  and scoring.yaml). For job matching: `fastembed` (runs the embedding model on the CPU through
  ONNX Runtime, about 150 MB installed), `numpy` (vector maths), `sqlite-vec` (the vector
  table extension) and `sqlean.py` (a `sqlite3` module that can load extensions, used only for
  `data/embeddings.db`, because the local Python's `sqlite3` cannot).
- **Dev group:** `pytest`, `respx` (HTTP mocking), `ruff`.
- **Notebook group:** `jupyterlab`, `ipykernel`, `nbclient`, `pandas`, for the notebooks in
  `backend/notebooks/` (not needed by the backend).
- **pytest:** `testpaths = ["tests"]`, quiet output.
- **ruff:** line length 100, target Python 3.12, `alembic/versions` excluded; rule sets E, F, I
  (import order), B (bugbear), UP (pyupgrade), SIM (simplify); E501 ignored (formatter handles
  length); FastAPI's `Depends`/`Query`/`Body` allowed as default arguments.

---

## .claude/launch.json

Configuration for Claude Code's preview pane: four named dev servers, a production pair and a dev
pair so two checkouts can run side by side.

| Name | Runs | Port |
|---|---|---|
| `backend` | `make backend UVICORN_PORT=8427` | 8427 |
| `frontend` | `make frontend UVICORN_PORT=8427 FRONTEND_PORT=5180` | 5180 |
| `dev-backend` | `make backend UVICORN_PORT=8437` | 8437 |
| `dev-frontend` | `make frontend UVICORN_PORT=8437 FRONTEND_PORT=5190` | 5190 |

Each entry passes its ports to `make`, which overrides `.env`, so the preview always opens the port
its server listens on and each frontend proxies to its own backend. To change a port, change both
the `runtimeArgs` value and `port` of the entry.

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
