# jobhunt

Personal job-search tool: discovers where ~500 Indian tech companies post jobs, fetches listings
with one adapter per job platform, stores them in a database and on disk, and serves a FastAPI
backend plus a React frontend to browse, filter and track applications.

**Data rule:** nothing is guessed. A field that isn't in the source is stored as `null`; a company
that can't be scraped is tagged with a status and reason.

## Layout

```
backend/            FastAPI app, SQLAlchemy models, Alembic migrations, adapters, tests
  jobhunt/          python package (settings, db, models, seed, discover, scrape, api)
  jobhunt/adapters/ one module per job platform; custom_configs/ holds per-site selectors
  alembic/          migrations
  tests/            pytest (fixtures = recorded responses, no network)
frontend/           React + Vite + TypeScript + TanStack Query + Tailwind
data/input/         companies.csv (the 500-company research input)
data/discovery/     discovery_results.csv, adapter_coverage.csv
data/jobs/          data/jobs/{company_slug}/{job_id}/ (job.json, descriptions, raw source)
config.yaml         your filters + schedule (no code edits needed)
.env                runtime settings / secrets (copy from .env.example)
```

## Requirements

Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 22, make. Docker optional.

## Setup and run

```bash
make setup      # uv sync, playwright chromium, npm install, .env, migrate DB, seed 500 companies
make dev        # backend on http://localhost:8010 (docs at /docs), frontend on http://localhost:5180
make test       # pytest + frontend type-check/build
make lint       # ruff
make discover   # Phase 1: visit each careers site, write data/discovery/discovery_results.csv
make scrape     # Phase 2/3: run adapters, fill data/jobs/ and the jobs table
```

Pass extra args with `ARGS`, e.g. `make discover ARGS="--company 'Razorpay'"`.

### Docker

```bash
docker compose up --build
```

`./data` and `config.yaml` are mounted into the backend container.

## Database

SQLite at `data/jobhunt.db` by default. To use Postgres, set `JOBHUNT_DATABASE_URL` in `.env`
(and add a driver such as `psycopg`), then `make migrate`. Schema changes go through Alembic:

```bash
cd backend && uv run alembic revision --autogenerate -m "describe change" && uv run alembic upgrade head
```

## Crawling policy

Honours `robots.txt`, ~1 request/second per domain, identifiable User-Agent, cached responses,
retries with backoff. Never logs in, never bypasses captchas. LinkedIn, Naukri, Indeed and
Glassdoor are not scraped; companies that only post there are tagged `EXTERNAL_BOARD_ONLY`.

## Discovery (Phase 1)

`make discover` visits every company's careers page with headless Chromium and records which job
platform it uses, the board token, and the JSON API the page calls.

```bash
make discover                                   # all companies (cached results < 7 days are reused)
make discover ARGS="--refresh"                  # re-visit everything
make discover ARGS="--company Razorpay --company CRED --refresh"
make discover ARGS="--status FAILED --status BLOCKED"   # retry only those
make discover ARGS="--report-only"              # rebuild CSV/DB from cached results
```

Outputs:

| Path | Contents |
| --- | --- |
| `data/discovery/discovery_results.csv` | one row per company: platform, token, API endpoint, evidence, status, error, CSV corrections |
| `data/discovery/raw/{slug}.json` | full per-company result incl. every page visited |
| `data/discovery/network/{slug}.json` | job-like JSON responses and jobs-API calls the page made (input for adapters) |
| `data/cache/pages/{slug}/p*.html` | rendered HTML of each visited page |
| `data/discovery/discovery.log` | run log |

Statuses: `OK` (platform + token or JSON endpoint found), `NEEDS_BROWSER` (jobs are only in rendered
HTML, or platform known but its API wasn't captured), `BLOCKED` (robots.txt, bot wall, login),
`NO_CAREERS_PAGE`, `EXTERNAL_BOARD_ONLY` (only LinkedIn/Naukri/etc.), `FAILED` (with reason;
`NO_JOB_LISTINGS:` means the careers page loaded but showed no openings, ATS or job API).

How evidence is ranked: a URL the page actually requested (network) or that we navigated to beats an
iframe, which beats a link, which beats a script tag. Tokens for Greenhouse, Lever, Ashby, Workable
and Workday are confirmed with one request to the public API.

Politeness: robots.txt parsed per RFC 9309 (longest match wins, via Protego), ~1 req/s per
registrable domain (3 s for Workday's shared hosts), images/fonts/media not downloaded, LinkedIn /
Naukri / Indeed / Glassdoor never requested.

## Adapters (Phase 2)

One module per job platform in `backend/jobhunt/adapters/`, auto-registered (any module with a class
that has `name`, `can_handle`, `fetch_jobs`, `normalize`). `make scrape` runs the matching adapter for
every company and writes `data/discovery/adapter_coverage.csv` (+ the Companies page in the UI).

| Adapter | Source | Notes |
| --- | --- | --- |
| greenhouse | `boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | posted = `first_published` |
| lever | `api.lever.co/v0/postings/{token}?mode=json` (paged) | posted = `createdAt` |
| ashby | `api.ashbyhq.com/posting-api/job-board/{token}` | structured compensation when published |
| workable | widget list + `api/v2/accounts/{slug}/jobs/{shortcode}` | numeric widget ids resolved via canonical link |
| smartrecruiters | public `careers.smartrecruiters.com/{id}` pages + job-page microdata | API is robots-disallowed; only jobs linked without the API are reachable |
| workday | CXS `POST .../jobs` + per-job detail | country filter via facets; 3 s/request (shared host) |
| keka | `{t}.keka.com/careers/api/jobs/default/active` | only `/careers` is robots-allowed |
| kula | Next.js data on `careers.kula.ai/{slug}` | `/api/` robots-disallowed |
| zoho_recruit | hidden JSON on `/jobs/{portal}` + detail pages | JSON API robots-disallowed |
| oracle_hcm | `hcmRestApi .../recruitingCEJobRequisitions` + details | country via LOCATIONS facet |
| successfactors | RMK `/search/?startrow=N` + job-page microdata (sitemap fallback) | `/services/` robots-disallowed |
| phenom | `phApp.ddo` JSON on search/job pages | country via facet, sorted "Most recent" |
| eightfold | `/api/pcsx/search` + `position_details` | `location=India` passed explicitly |
| darwinbox | `/ms/candidateapi/job/alljobs` + detail | currently blocked by Cloudflare (403); not bypassed |
| custom_json | per-company `custom_configs/{slug}.yaml` (`type: json`) | explicit field mapping, see README_configs.md |
| generic_browser | per-company `custom_configs/{slug}.yaml` (`type: browser`) | only pages with schema.org JobPosting or reviewed selectors |

Data rules every adapter follows: `null` when a field isn't in the source; `posted_date` only from a
field meaning posted/published (never created/updated, never "3 days ago"); ambiguous numeric dates
left null; salary only when stated and shown; experience from structured fields or an explicit
"N years … experience" phrase. `config.yaml` → `scrape.countries` limits platforms that can filter
server-side (default India). Manual, evidence-backed corrections live in `adapters/overrides.yaml`.

Tests: every adapter replays a recorded real response from `backend/tests/fixtures/<adapter>/`
(no network). Record / rebuild:

```bash
cd backend && uv run python -m jobhunt.adapters.record_fixture greenhouse "Razorpay"
cd backend && uv run python -m jobhunt.adapters.record_fixture greenhouse --replay   # after parser changes
```

## Storage (Phase 3)

`make scrape` stores every job twice:

- **Database** `jobs` table, unique on `(company_name, job_id)`. Re-runs update source fields but never
  your tracking fields (`track_status`, `notes`, `applied_on`) or `first_seen_at`.
- **Folder** `data/jobs/{company_slug}/{job_id}/`: `job.json` (all fields + `first_seen_at`,
  `last_seen_at`, `is_active`), `description.txt`, `description.html` (only when the source has a
  description), `raw_response.json` (unmodified source record), `page.html` (HTML-scraped jobs), and
  `attachments/` (PDF/DOC/TXT JDs linked from the posting, saved as-is).

New and closed jobs:

- Every job first seen in a run gets a `new_job_events` row and a line in
  `data/scrape/new_jobs/run_{id}.csv`.
- Jobs that disappear are set `is_active = false` (never deleted), but only when that company's fetch
  succeeded, was complete (adapter not partial, e.g. SmartRecruiters is always partial), and didn't
  collapse to under half of the previously active jobs. Otherwise closing is skipped and the reason
  is logged in the coverage note.
- A job that reappears is reactivated.

## API (Phase 4)

`make backend` serves the API on http://localhost:8010 (override with `BACKEND_PORT=…`); interactive docs at `/docs`.

| Endpoint | What it does |
|---|---|
| `GET /jobs` | Search and filter jobs, paginated (`page`, `page_size` ≤ 200). Returns `{items, total, page, page_size}` |
| `GET /jobs/facets` | Values and counts for the filter dropdowns |
| `GET /jobs/{id}` | Full job, including description and the list of stored files |
| `GET /jobs/{id}/files/{name}` | A stored file. Scraped HTML is served as inert plain text |
| `PATCH /jobs/{id}` | Tracking: `track_status` (new/saved/applied/interviewing/rejected/offer), `notes`, `applied_on`. Only fields sent are changed; `null` clears |
| `GET /export` | CSV of every job matching the same filters as `/jobs` (`include_description=true` adds the text) |
| `GET /companies`, `GET /companies/{id}` | Coverage per company, with active job counts and recent errors (filters: `status`, `adapter`, `q`) |
| `POST /scrape` | Start a background scrape: `{}` for all, or `{"companies": [...], "adapters": [...]}`. 409 if one is already running |
| `GET /scrape` | Is a scrape running? Log: `data/scrape/api_scrape.log` |
| `GET /runs`, `GET /runs/{id}` | Scrape history, with errors per run |
| `GET /schedule` | The daily scrape time and next run |
| `GET/POST/PATCH/DELETE /saved-searches` | Named filter sets (`filters` holds `/jobs` query params) |

**Search (`q`)** uses an SQLite FTS5 index over the title, company, department, location and description. Title matches rank highest. Syntax:
- `python backend`: both words (prefix match)
- `"data engineer"`: an exact phrase
- `-sales`: exclude a word
- `java OR kotlin`: either word

Matches in `snippet` are wrapped in ⟦ ⟧.

**Filters** (repeat a parameter for several values):
- `company`, `platform`, `country` (`unknown` = not stated), `city` (matches the city or the raw location text), `workplace`, `employment_type`, `status`
- `posted_within_days`, `posted_after`, `seen_after` (for "new since my last visit"), `run_id` (jobs first seen in that run)
- `experience` (your years), `has_salary`, `exclude` (title words), `include_closed`
- `profile=true` also applies `config.yaml` `filters`

**Sort:** `sort` = relevance / posted / first_seen / company / title / closing, with `order` = asc or desc. Unknown values always sort last.

**Null handling:** a filter never matches a job whose value is unknown. The one exception is `experience`, which keeps jobs that don't state a requirement. Nothing is inferred to make a job match.

**Daily scrape:** when `JOBHUNT_SCHEDULER_ENABLED=true`, the API starts a full scrape every day at `config.yaml` → `schedule.daily_scrape_time` (in `timezone`). Scrapes run as a separate `python -m jobhunt.scrape` process, the same code path as `make scrape`, and only one runs at a time.

## Frontend (Phase 5)

`make dev` serves the UI at http://localhost:5180, proxying `/api` to the backend.

- **Jobs** (`/`): search box and filter panel with counts, sorting and paging.
  - All filter state lives in the URL, so the back button and links work.
  - **New since your last visit:** a banner shows how many jobs appeared since you last opened the app, with "Show only new" and "Mark all seen". Rows are badged NEW. The visit time is kept in the browser's localStorage.
  - **Save search** and **Export CSV** use the current filters.
  - Change a job's tracking status straight from the list.
- **Job detail** (`/jobs/:id`):
  - Every field, with "not stated" where the source gave nothing.
  - The description, sanitized with DOMPurify (formatting only: no scripts, images or styles).
  - Apply and source links, the stored files, and tracking (status, applied date, notes).
- **Tracker** (`/tracker`): a kanban board (Saved → Applied → Interviewing → Offer / Rejected). Drag cards between columns or use each card's status menu. Cards show notes, the applied date, and whether the posting has closed.
- **Saved searches** (`/searches`): live match counts and "new since last visit" counts for each search; open, rename or delete.
- **Live scrape** (`/scrape`): progress of the running scrape (or any earlier run), refreshed every 2 seconds:
  - Companies done, failed, blocked, skipped (no adapter), in progress and waiting.
  - Jobs from finished companies: new vs already stored (old), changed, closed.
  - For each company in progress: what it's doing, elapsed time, requests sent, the last URL and HTTP status, and any rate-limit back-off.
  - The process itself: stage, command, process ID, concurrency, last heartbeat. A heartbeat older than 30 s marks the run as stopped.
  - The scrape writes these snapshots to `data/scrape/live/run_{id}.json`. Runs from before this feature are rebuilt from `scrape.log` and show finished companies only.
- **Companies** (`/companies`):
  - Coverage by status and adapter, with active job counts linking to each company's jobs.
  - Expand a row for evidence, endpoints and recent errors.
  - **Re-run** scrapes one company now; you can also re-run a whole adapter or everything.
  - A live banner shows whether a scrape is running and when the next daily scrape is.
  - **Recent runs**, with per-run errors and links to that run's new jobs.

The daily scrape runs inside the backend. It only fires while `make dev` (or `make backend`) is running. If the Mac was asleep at the scheduled time, it runs once when the Mac wakes.
