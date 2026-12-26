# jobhunt

Personal job-search tool: discovers where ~500 Indian tech companies post jobs, fetches listings
with one adapter per job platform, stores them in a database and on disk, and serves a FastAPI
backend plus a React admin console to browse jobs and watch scraping. It is the **scraping
backend only**: user onboarding, resume matching and suggestions belong to a separate service
that reads jobs from `GET /feed/jobs`. Full technical documentation: [`docs/`](docs/README.md).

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
make dev        # backend on http://localhost:8427 (docs at /docs), frontend on http://localhost:5180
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

`robots.txt` is not checked (`crawl.respect_robots_txt: false` in `config.yaml`; set it to `true`
to honour it again). Requests send the User-Agent from `JOBHUNT_USER_AGENT` in `.env` (default
`jobhunt-personal/0.1 (+personal job-search tool)`); browser pages send a Chrome prefix followed by it. ~1 request/second per
domain (3 s for Workday's shared hosts). On a 429 or 503 the whole host is paused (for
`Retry-After` if the site sends one, as seconds or a date; otherwise 30 s, 60 s, 120 s) and its
per-request delay doubles for the rest of the run; a site asking for more than 5 minutes is not
retried that run. Responses are cached (1 h for listings, `crawl.detail_cache_hours`, default 72 h,
for per-job detail pages); a stale cached copy with an `ETag` / `Last-Modified` is revalidated, and
a `304 Not Modified` reuses it. Never logs in, never bypasses captchas. LinkedIn, Naukri, Indeed and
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

Politeness: robots.txt, when `crawl.respect_robots_txt` is on, parsed per RFC 9309 (longest match
wins, via Protego); ~1 req/s per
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
| smartrecruiters | public `careers.smartrecruiters.com/{id}` pagination + job-page structured data | compares each location with its published total |
| workday | CXS `POST .../jobs` + per-job detail | country facets, seven-day detail window, 3 s/request across tenants |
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

Adapters use a published or posted date for `posted_date`. Workday also supports relative posting
labels such as "Posted 3 Days Ago" by anchoring them to the listing response date. Fields with
unknown values are left null. Salary is recorded when stated and shown, and experience comes from
structured fields or an explicit "N years … experience" phrase. `config.yaml` → `scrape.countries`
limits supported boards to the configured countries (default India). Manual, evidence-backed
corrections live in `adapters/overrides.yaml`.

### Workday jobs posted in the last seven days

```bash
make scrape ARGS="--adapter workday --exact --company BrowserStack --company Adobe --company Ciena --concurrency 1"
curl 'http://localhost:8427/jobs?platform=Workday&posted_within_days=7'
```

In the Jobs UI, select **Workday** and set **Posted within (days)** to **7**.
`scrape.workday_detail_days` controls which missing descriptions the scraper fetches. It is `null` in
the repo config: jobs up to 7 days old, up to 30 days after more than 7 days without a successful
scrape of that company, and every job on its first scrape. A number is used as it is. Newest jobs come
first. The scraper pages through the country's listings to track which jobs are still open. If a
detail request is throttled, it saves the listings and leaves the remaining details for a later run.

Tests: every adapter replays a recorded real response from `backend/tests/fixtures/<adapter>/`
(no network). Record / rebuild:

```bash
cd backend && uv run python -m jobhunt.adapters.record_fixture greenhouse "Razorpay"
cd backend && uv run python -m jobhunt.adapters.record_fixture greenhouse --replay   # after parser changes
```

### Manual import of Darwinbox pages (browser capture)

Darwinbox's job API answers this tool with a Cloudflare 403 (it is not bypassed). If a company's
Darwinbox careers page opens normally in your own browser **while signed out** (no sign-in, no
captcha), you can import what your browser received:

1. Open the careers page (e.g. `https://1mg.darwinbox.in/ms/candidatev2/main/careers/allJobs`).
   If it asks you to sign in, stop: that page stays manual.
2. Open DevTools → Network, tick **Preserve log**, reload, then scroll / click "next" until every
   job page has loaded. Optionally open individual jobs to capture their descriptions.
3. Right-click the request list → **Save all as HAR (with content)**. (Firefox: ⚙ → Save All As HAR.)
4. Import it:

```bash
make import COMPANY="Tata 1mg" FILES=~/Downloads/1mg.darwinbox.in.har
```

Only the `/ms/candidateapi/job/alljobs` and `/ms/candidateapi/job/{id}` response bodies for that
company's Darwinbox host are read; headers and cookies in the HAR are ignored and the HAR is not
copied. You can also pass a single saved JSON response body. Jobs get the source platform
"Darwinbox (manual import)"; the capture date (the HAR's own timestamp) is in the company note and
the run (`scrape_runs.kind = 'import'`). Jobs missing from an import are closed only when the
capture provably has the whole list (pages 1..n present, last page short); otherwise nothing is
closed. The company's status stays the live scrape's verdict (e.g. BLOCKED). A job whose detail
wasn't opened has no description, and its posted date stays raw (the timezone comes from the detail).

## Storage (Phase 3)

`make scrape` stores every job twice:

- **Database** `jobs` table, unique on `(company_name, job_id)`. Re-runs update source fields but never
  `first_seen_at`. `updated_at` moves only when a job is created, edited, closed or reopened
  (it is the cursor of `GET /feed/jobs`).
- **Folder** `data/jobs/{company_slug}/{job_id}/`: `job.json` (all fields + `first_seen_at`,
  `last_seen_at`, `is_active`), `description.txt`, `description.html` (only when the source has a
  description), `raw_response.json` (unmodified source record), `page.html` (HTML-scraped jobs), and
  `attachments/` (PDF/DOC/TXT JDs linked from the posting, saved as-is).

New and closed jobs:

- Every job first seen in a run gets a `new_job_events` row and a line in
  `data/scrape/new_jobs/run_{id}.csv`.
- Jobs that disappear are set `is_active = false` (never deleted), but only when that company's fetch
  succeeded, was complete according to the adapter, and didn't
  collapse to under half of the previously active jobs. Otherwise closing is skipped and the reason
  is logged in the coverage note.
- A job that reappears is reactivated.

## API (Phase 4)

`make backend` serves the API on http://localhost:8427; interactive docs at `/docs`. The port is
`UVICORN_PORT` in `.env`; uvicorn reads it itself, and the frontend's dev proxy uses the same
value. To run uvicorn by hand from `backend/`, load `.env` into the shell first:
`set -a; source ../.env; set +a; uv run uvicorn jobhunt.main:app --reload`.

| Endpoint | What it does |
|---|---|
| `GET /jobs` | Search and filter jobs, paginated (`page`, `page_size` ≤ 200). Returns `{items, total, page, page_size}` |
| `GET /jobs/facets` | Values and counts for the filter dropdowns |
| `GET /jobs/{id}` | Full job, including description and the list of stored files |
| `GET /jobs/{id}/files/{name}` | A stored file. Scraped HTML is served as inert plain text |
| `GET /feed/jobs` | Change feed for downstream services: every job created, edited, closed or reopened, oldest change first, with a `next_cursor` to resume from. See [docs/integration.md](docs/integration.md) |
| `GET /export` | CSV of every job matching the same filters as `/jobs` (`include_description=true` adds the text) |
| `GET /companies`, `GET /companies/{id}` | Coverage per company, with active job counts and recent errors (filters: `status`, `adapter`, `q`) |
| `GET /analytics` | Breakdowns computed fresh from the database: categories, company concentration, seniority, posting age and month. Filters: `country` (default India; empty = all), `posted_from` / `posted_to` (inclusive; undated jobs are counted as excluded, never placed), `exclude_top` (leave out the N largest companies) |
| `GET /analytics/scrape` | Scrape health from `company_runs` (one row per company per run): per day, companies tried / OK / failed, new companies, transitions vs each company's previous day (stayed OK, recovered, regressed, still failing), and nearest-rank p50/p80/p90/p95/p99 time per company for the OK and failed cohorts; per company, a 7-day verdict (healthy, regressed, recovered, flaky, still failing, new) with `jobs_drop` / `slow` flags. Days are in the schedule timezone, by run start. `full_runs_only=true` keeps only runs over all companies and scheduled chunks |
| `POST /scrape` | Start a background scrape: `{}` for all, or `{"companies": [...], "adapters": [...]}`. 409 if one is already running |
| `GET /scrape` | Is a scrape running? Log: `data/scrape/api_scrape.log` |
| `GET /runs`, `GET /runs/{id}` | Scrape history, with errors per run |
| `POST /runs/{id}/resume` | Continue an interrupted or failed run with only the companies it hadn't finished |
| `POST /runs/{id}/cancel` | Stop a run for good (never resumed) |
| `GET /schedule` | The scrape window, timezone, next chunk start, companies still due today per lane (fast/slow) and why others are held back (done today, host cooling down, failure backoff, BLOCKED) |

**Search (`q`)** uses an SQLite FTS5 index over the title, company, department, location and description. Title matches rank highest. Syntax:
- `python backend`: both words (prefix match)
- `"data engineer"`: an exact phrase
- `-sales`: exclude a word
- `java OR kotlin`: either word

Matches in `snippet` are wrapped in ⟦ ⟧.

**Filters** (repeat a parameter for several values):
- `company`, `platform`, `country` (`unknown` = not stated), `city` (matches the city or the raw location text), `workplace`, `employment_type`
- `posted_within_days`, `posted_after`, `seen_after` (for "new since my last visit"), `run_id` (jobs first seen in that run)
- `experience` (your years), `has_salary`, `exclude` (title words), `include_closed`
- `profile=true` also applies `config.yaml` `filters`

**Sort:** `sort` = relevance / posted / first_seen / company / title / closing, with `order` = asc or desc. Unknown values always sort last.

**Null handling:** a filter never matches a job whose value is unknown. The one exception is `experience`, which keeps jobs that don't state a requirement. Nothing is inferred to make a job match.

**Scheduled scrapes:** when `JOBHUNT_SCHEDULER_ENABLED=true`, the API runs a continuous queue between `window_start` and `window_end` (in `timezone`, default 09:00–18:00 America/New_York), planned from each company's run history (`backend/jobhunt/planner.py`). Companies go in two lanes that run side by side, one chunk at a time each: **slow** (Workday, browser-rendered sites, or a typical run of 2+ min; 4 companies in parallel) and **fast** (the rest; 8 in parallel). A chunk is about `chunk_minutes` of estimated work, and the next one is planned and started within a minute of the last ending, so nothing waits for a slot. Order within a lane: companies with no success for 48h+ first, then fast healthy ones, slow ones, and last run's failures late in the day; a company 24h+ stale moves up a group. Held back: companies done today, failed twice today, failing repeatedly (waits 1, 2, 4… up to 7 days), BLOCKED (retried weekly), or on a host that answered 429/503 (`crawl.host_cooldown_minutes`, default 30, stored in `data/scrape/host_cooldowns.json`). Each company also has a time limit of 3× its usual successful run time (at least 10 min, at most 3 h). The window end is soft: a running chunk finishes and the rest carries over, moving up tomorrow because it's stale. A manual scrape pauses both lanes. `make scrape ARGS="--batch 3/9"` still splits companies into fixed batches by hand.

## Stopping and resuming

Every company is checkpointed the moment it finishes (`company_runs` row + run totals, in one
transaction), so a scrape that stops part-way loses only the companies that were in flight.

- Ctrl-C / `kill` → the run is marked `interrupted`.
- `kill -9`, a crash, a reboot → the run stays `running`, but its process is gone; the API notices
  within a minute (pid check on this machine, heartbeat elsewhere) and marks it `interrupted`.
- While the API runs (`JOBHUNT_AUTO_RESUME=true`, the default), interrupted runs from the last
  48 h are relaunched with `python -m jobhunt.scrape --resume RUN_ID`, which scrapes only the
  companies without a checkpoint. A run is auto-resumed at most 5 times.
- By hand: `make resume RUN=123` or `POST /runs/123/resume` (also works for `failed` runs).
  `POST /runs/123/cancel` stops a run for good.
- Restarting the API does not stop a scrape: scrape processes run in their own session.

Details: [docs/system-design.md](docs/system-design.md#8-resuming-after-a-stop).

## Frontend (Phase 5)

`make dev` serves the UI at http://localhost:5180, proxying `/api` to the backend.

- **Jobs** (`/`): search box and filter panel with counts, sorting and paging.
  - All filter state lives in the URL, so the back button and links work.
  - **New since your last visit:** a banner shows how many jobs appeared since you last opened the app, with "Show only new" and "Mark all seen". Rows are badged NEW. The visit time is kept in the browser's localStorage.
  - **Export CSV** uses the current filters.
- **Job detail** (`/jobs/:id`):
  - Every field, with "not stated" where the source gave nothing.
  - The description, sanitized with DOMPurify (formatting only: no scripts, images or styles).
  - Apply and source links and the stored files.
- **Live scrape** (`/scrape`): progress of the running scrape (or any earlier run), refreshed every 2 seconds:
  - Companies done, failed, blocked, skipped (no adapter), in progress and waiting.
  - Jobs from finished companies: new vs already stored (old), changed, closed.
  - For each company in progress: what it's doing, elapsed time, requests sent, the last URL and HTTP status, and any rate-limit back-off.
  - The process itself: stage, command, process ID, concurrency, last heartbeat. A heartbeat older than 30 s marks the run as stopped.
  - The scrape writes these snapshots to `data/scrape/live/run_{id}.json`. Runs from before this feature are rebuilt from `scrape.log` and show finished companies only.
- **Analytics** (`/analytics`): recomputed from the live database every time the page loads, regains focus or you press Refresh.
- **Scrape health** (`/scrape-health`): is scraping getting better or worse? Daily stacked columns of what happened to each attempted company, the duration percentiles per cohort, and a per-company 7-day status strip with a verdict. "Needs attention" lists regressed and flaky companies plus OK runs that returned under half their usual jobs or took over twice as long. History before 2026-11-29 was backfilled with `uv run python -m jobhunt.run_history` (from live snapshots; runs 19-27 predate snapshots and come from scrape.log, with per-company times rebuilt by `uv run python -m jobhunt.tools.retime_log_runs RUN:CONCURRENCY ...` from the log's finish times, the runner's name-ordered FIFO start order and macOS sleep periods; checked against run 53: 294/300 companies within 1 s); every scrape now records its own rows and catches up on any missing runs.
  - Filters: posted-date range (pickers, or Last 7 / 30 / 90 days / 1 year / Any date), India or all countries, and "Without top 5" companies. The filters are kept in the URL.
  - Sections: company coverage, jobs by skill category, company concentration, seniority (and how each level was decided), posting age, postings by month, and age by category.
  - Categories and levels come from rules in `backend/jobhunt/classify.py` (title first, then department; the experience field, then title words, then years stated in the description). Anything those rules can't place is "unclear", and jobs with no published date are "not stated".
- **Companies** (`/companies`):
  - Coverage by status and adapter, with active job counts linking to each company's jobs.
  - Expand a row for evidence, endpoints and recent errors.
  - **Re-run** scrapes one company now; you can also re-run a whole adapter or everything.
  - A live banner shows whether a scrape is running, the scrape window, how many companies are still due today per lane, and why others are held back.
  - **Recent runs**, with per-run errors and links to that run's new jobs.

Scheduled scraping runs inside the backend. It only fires while `make dev` (or `make backend`) is running and the clock is inside the window. When the Mac wakes inside the window, the queue simply continues with the most overdue companies.
