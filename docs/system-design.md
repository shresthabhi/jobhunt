# System design

How the jobhunt scraping backend is put together, why it is built this way, how it survives
being stopped, and how it can grow. For table-level detail see
[database-design.md](database-design.md); for the contract other services use, see
[integration.md](integration.md); for every file and function, see [code/](code/backend/jobhunt/README.md).

---

## 1. What this system is (and is not)

**It is** a job-scraping backend. It keeps an up-to-date, de-duplicated copy of the job postings
of ~740 companies (mostly Indian tech companies), straight from each company's own careers site
or applicant tracking system (ATS: the software companies use to publish jobs, such as
Greenhouse, Workday or Lever).

**It is not** a product for job seekers. Onboarding users, parsing résumés, matching résumés to
jobs, suggestions, application tracking and saved searches all belong to a **separate service**
that reads jobs from this one through [`GET /feed/jobs`](integration.md). (Tracking and saved
searches existed here earlier and were removed on 2026-12-01.)

```mermaid
flowchart LR
    subgraph this["jobhunt (this repo): scraping backend"]
        S[Scheduler + scrape workers] --> DB[(SQLite<br/>jobs, companies, runs)]
        S --> FILES[/data/jobs/ files/]
        DB --> API[FastAPI]
        FILES --> API
    end
    WEB((Company careers sites<br/>and ATS APIs)) -->|polite HTTP / headless browser| S
    API -->|GET /feed/jobs| MATCH[Matching service<br/>users, résumés, suggestions]
    API -->|/jobs, /runs, /analytics...| CONSOLE[Admin console<br/>frontend/]
```

Ground rule everywhere: **nothing is guessed**. A field the source doesn't state is stored as
`NULL`; a company that can't be scraped gets a status and a reason.

---

## 2. Building blocks

| Block | Where | Responsibility |
|---|---|---|
| Company list | `data/input/*.csv` → [`seed.py`](code/backend/jobhunt/seed.md) | Loads companies into the `companies` table |
| Discovery | [`discover.py`](code/backend/jobhunt/discover.md), [`discovery/`](code/backend/jobhunt/discovery/README.md) | Visits each careers page once (headless Chromium) and records which ATS it uses, the board token and the jobs API |
| Adapters | [`adapters/`](code/backend/jobhunt/adapters/README.md) | One module per ATS. Turn a company into a list of normalised `Job` records. Auto-registered |
| Polite HTTP client | [`crawl/polite.py`](code/backend/jobhunt/crawl/polite.md) | The only way adapters touch the network: per-domain delay, back-off on 429/503, disk cache, retries |
| Scrape runner | [`scrape.py`](code/backend/jobhunt/scrape.md) | Runs adapters for a set of companies, concurrently, with per-company time limits |
| Storage | [`storage.py`](code/backend/jobhunt/storage.md) | Upserts jobs into the DB and per-job folders; detects new, changed, closed, reopened jobs |
| Checkpoints | [`checkpoint.py`](code/backend/jobhunt/checkpoint.md) | Run lifecycle; records each finished company; detects dead runs; resume |
| Planner + scheduler | [`planner.py`](code/backend/jobhunt/planner.md), [`api/scheduler.py`](code/backend/jobhunt/api/scheduler.md) | Decides which companies to scrape next, in short chunks, inside a daily window |
| Launcher | [`api/launcher.py`](code/backend/jobhunt/api/launcher.md) | Starts scrape worker processes; resumes and cancels runs |
| API | [`main.py`](code/backend/jobhunt/main.md), [`api/`](code/backend/jobhunt/api/README.md) | Read access to jobs/companies/runs/analytics, the change feed, scrape control |
| Live progress | [`live.py`](code/backend/jobhunt/live.md), [`crawl/progress.py`](code/backend/jobhunt/crawl/progress.md) | Per-second JSON snapshot of a running scrape, for the console |
| Reports | [`reports.py`](code/backend/jobhunt/reports.md) | CSV files after each run (new jobs, adapter coverage) |
| Admin console | [`frontend/`](code/frontend/README.md) | React pages to browse jobs and watch scraping health |

---

## 3. Processes: who runs where

```mermaid
flowchart TB
    subgraph API["API process (uvicorn jobhunt.main:app)"]
        R[HTTP routers]
        T["one-minute tick (APScheduler thread)<br/>1. recover dead runs<br/>2. start next queue chunks"]
    end
    T -->|spawn: python -m jobhunt.scrape ...| W1["scrape worker<br/>lane 'fast' (8 companies at once)"]
    T -->|spawn| W2["scrape worker<br/>lane 'slow' (4 at once)"]
    R -->|POST /scrape| W3[manual scrape worker]
    CLI["make scrape / make resume"] --> W4[CLI scrape worker]
    W1 & W2 & W3 & W4 --> DB[(SQLite, WAL mode)]
    R --> DB
```

* **The API process** serves HTTP and, on a background thread, ticks once a minute. Each tick
  first resumes runs whose worker died, then (if the daily window is open) starts the next chunk
  for each idle lane.
* **Scrape workers are separate processes** (`python -m jobhunt.scrape`). Scrapes take minutes to
  hours and may drive a headless browser; a separate process keeps the API responsive and runs
  exactly the same code path as `make scrape`. Workers are started in their own OS session, so
  restarting the API (including `--reload` on code edits) **does not** stop them.
* **Two lanes** run side by side: *slow* (Workday, browser-rendered sites, anything whose
  typical run is ≥ 2 min) and *fast* (the rest), so one 70-minute Workday board never holds up
  forty quick Greenhouse boards. A manual scrape runs alone and pauses both lanes.
* **One writer at a time.** SQLite allows one writer; inside a worker, saves go through an
  `asyncio.Lock`, and across processes SQLite's `busy_timeout` (60 s) makes the second writer wait
  instead of failing.

---

## 4. Life of a scrape run

```mermaid
sequenceDiagram
    participant Tick as API tick
    participant L as launcher
    participant W as scrape worker
    participant A as adapter
    participant H as PoliteClient
    participant S as storage
    participant C as checkpoint
    Tick->>L: lane idle, chunk planned
    L->>W: spawn python -m jobhunt.scrape --exact --company ...
    W->>C: create_run(planned company ids, options)
    loop each company (N at a time)
        W->>A: fetch_jobs(company, client)  [time limit = 3x usual]
        A->>H: GET/POST (rate-limited, cached)
        H-->>A: responses
        A-->>W: RawJob list
        W->>W: normalize + finalize each job, download attachments
        W->>S: persist_company (one DB transaction + job folders)
        W->>C: record_company (company_runs row, company status, run totals)
    end
    W->>C: finish(done)
    W->>W: reports: new_jobs/run_{id}.csv, adapter_coverage.csv
```

Per company, in [`scrape.run_company`](code/backend/jobhunt/scrape.md):

1. **Pick the adapter.** [`registry.adapter_for`](code/backend/jobhunt/adapters/registry.md)
   asks each adapter, in priority order, "can you handle this company?" (based on the detected
   platform, board token, endpoint, or a per-company config file). Generic fallbacks go last.
2. **Incremental hints** (Workday only today): the last successful run time and the job ids
   already stored with a description, so the adapter can skip detail requests for known jobs.
3. **Fetch** with a time limit of 3× the company's usual successful duration (at least 10 min,
   at most 3 h). Adapters may mark the result *partial* (e.g. rate-limited half-way).
4. **Normalise** each raw record into the shared `Job` shape and run `finalize_job` (shared
   cleanup: dates, locations, experience, salary — only when explicitly stated).
5. **Attachments** (JD PDFs linked from postings) are downloaded; a failed download is recorded,
   never fatal.
6. **Persist** ([`storage.persist_company`](code/backend/jobhunt/storage.md)): upsert on
   `(company_name, job_id)`, write `data/jobs/{company}/{job}/` files, record new jobs, close
   jobs that disappeared — but only if the fetch was complete and didn't collapse to under half
   of the previously active jobs (a sudden collapse is more likely a broken fetch than mass
   closures).
7. **Checkpoint** ([`checkpoint.record_company`](code/backend/jobhunt/checkpoint.md)).

A company that throws is recorded as `FAILED` or `BLOCKED` (403 / bot wall) with the reason; it
never stops the run.

---

## 5. Scheduling

Configured in `config.yaml` → `schedule` (window, timezone, chunk size). The planner
([`planner.py`](code/backend/jobhunt/planner.md)) ranks companies from their history in
`company_runs`:

| Order | Who | Why |
|---|---|---|
| first | not scraped successfully for 48 h+ | starvation guard |
| group 0 | fast and healthy | most jobs per minute |
| group 1 | slow but healthy | mid-day |
| group 2 | failed last time | late, after hosts have recovered |
| skipped | no adapter, done today, host cooling down after a 429/503, failure backoff (1, 2, 4… ≤ 7 days), BLOCKED and tried within 7 days, tried twice today | don't waste requests |

A chunk is about `chunk_minutes` of *estimated* work (median of the company's last five
durations). When a chunk ends, the next is planned from fresh numbers within a minute. The window
end is soft: a running chunk finishes, the rest carries over and, being stale, moves up tomorrow.
The tick compares against the wall clock every minute, so a laptop that slept simply continues.

---

## 6. Politeness and resilience

| Concern | Mechanism |
|---|---|
| Don't hammer a site | ~1 request/s per registrable domain; 3 s for Workday's shared hosts |
| Site says "slow down" (429/503) | Pause that whole host (`Retry-After` if sent, else 30/60/120 s), double its delay for the rest of the run; if it asks for > 5 min, give up on it this run. The host is put on cool-down for the scheduler (`data/scrape/host_cooldowns.json`) |
| Repeat requests | Disk cache under `data/cache/http/` (listings 1 h, job details 72 h); stale entries are revalidated with `ETag` / `Last-Modified` (`304` reuses the copy) |
| A board that never ends | Paging stops on a natural end (empty page, no new ids, reported total); a 1000-page guard only against sites that repeat pages forever. No caps on jobs |
| Hung company | Per-company time limit (see §4) |
| Broken fetch looks like closures | Closing skipped when the adapter is partial or the count collapsed (< 50 %) |
| Detail requests skipped | Storage keeps the previously stored description/dates instead of blanking them |
| Bot walls / captchas / logins | Never bypassed. Company is tagged `BLOCKED` with the reason |
| robots.txt | Configurable (`crawl.respect_robots_txt`); currently off by the owner's decision |

---

## 7. Resuming after a stop

**Goal:** if the backend (or the machine) stops in the middle of a scrape, the scrape continues
from where it stopped — without redoing finished companies and without duplicating anything.

### 7.1 The pieces

* **A plan.** When a run starts, its full list of company ids is saved in
  `scrape_runs.planned`, with its options (concurrency, cache TTL) in `scrape_runs.options`.
* **A checkpoint per company.** The moment a company finishes, one transaction writes its
  `company_runs` row, its status on `companies`, the run's running totals and any error. The
  `company_runs` row *is* the checkpoint: "this company is done for this run".
* **Signs of life.** The worker stores its `pid` and `host`, and refreshes `heartbeat_at` every
  30 s (and on each checkpoint).
* **A supervisor.** Every minute (and right at API start-up) the API's tick calls
  [`launcher.recover`](code/backend/jobhunt/api/launcher.md):
  1. any `running` run whose process is gone → `interrupted`;
  2. every `interrupted` run from the last 48 h that has a plan and was auto-resumed fewer than
     5 times → relaunched as `python -m jobhunt.scrape --resume <id>`.
* **Resume.** [`checkpoint.claim`](code/backend/jobhunt/checkpoint.md) loads the run, computes
  *planned − companies with a checkpoint row*, takes the run over (new pid/host, `resume_count+1`)
  and the worker scrapes only those. The live progress page keeps showing the earlier companies.

### 7.2 Run states

```mermaid
stateDiagram-v2
    [*] --> running: create_run
    running --> done: all planned companies checkpointed
    running --> interrupted: Ctrl-C / SIGTERM, or process found dead
    running --> failed: unexpected error in the runner
    running --> cancelled: POST /runs/{id}/cancel
    interrupted --> running: auto-resume (≤ 5 times, ≤ 48 h old) or manual resume
    failed --> running: manual resume (make resume RUN=id / POST /runs/{id}/resume)
    interrupted --> cancelled: cancel
    failed --> cancelled: cancel
    done --> [*]
    cancelled --> [*]
```

### 7.3 What happens when…

| Event | What the worker can do | Result |
|---|---|---|
| Ctrl-C, `kill`, OS shutdown (SIGTERM) | Unwinds normally | Run marked `interrupted`; API resumes it within a minute of being up |
| `kill -9`, crash, power cut | Nothing | Run stays `running`; the tick sees the pid is gone (same machine) or the heartbeat is > 3 min old (another machine) → `interrupted` → resumed |
| Laptop sleeps | Paused with everything else | Heartbeat goes stale, but on the same machine the **pid check wins**, so it is not mistaken for dead; it carries on after wake |
| API restarts / `--reload` | Worker keeps running (own session) | Nothing to resume; the new API process sees the live pid |
| API is down when the worker dies | — | Resumed at the next API start-up (first tick runs immediately) |
| A resumed run keeps dying | — | After 5 automatic resumes it is left `interrupted` for a person (`make resume` still works) |
| You want it to stop for good | — | `POST /runs/{id}/cancel`: marked `cancelled` (never resumed) and its process gets SIGTERM |

Verified end to end on 2026-12-01: a 14-company run was `kill -9`ed after 3 companies; within a
minute the API relaunched it with `--resume`, and the run finished with exactly 14 company rows.

### 7.4 Why it's safe to redo the in-flight company

The company that was mid-scrape when the process died is simply scraped again:

* jobs are upserted on `(company_name, job_id)` — no duplicates;
* `persist_company` is one transaction — a company's jobs are either all saved or not at all;
* a job first saved by the dead attempt is not "new" again (its `new_job_events` row exists);
* the disk HTTP cache makes the repeated requests cheap (most are cache hits).

The one gap: if the process dies *between* `persist_company` committing and `record_company`
committing (milliseconds), that company's jobs are saved but it is scraped once more on resume.
That is harmless for the same reasons.

---

## 8. Modularity: where to extend

| You want to… | Do this | Touches nothing else because… |
|---|---|---|
| Support a new ATS | Add `backend/jobhunt/adapters/<name>.py` with a class that has `name`, `can_handle`, `fetch_jobs`, `normalize` (+ a recorded fixture test) | The registry discovers modules automatically |
| Support one odd careers site | Add `adapters/custom_configs/<slug>.yaml` (`type: json`, `browser`, `cards`, `table`) | Config-driven adapters read it at run time |
| Fix a wrong platform/token for a company | `adapters/overrides.yaml` | Applied when building the company reference |
| Add companies | New CSV in `data/input/`, then `python -m jobhunt.seed <csv>` | Seeding is idempotent on name |
| Add an API surface | New router module in `api/`, include it in `main.py` | Routers share only the DB session dependency |
| Feed another system | Read `GET /feed/jobs` | The feed is the stable contract; internals can change |
| Change scheduling policy | `config.yaml` (window, chunk size), constants in `planner.py` | Planner is a pure function of history + now |
| Move to Postgres | `JOBHUNT_DATABASE_URL` + see §9 | SQLAlchemy models are portable; only search is SQLite-specific |

Layering rule: adapters know nothing about the database (they get a `CompanyRef`, return
`RawJob`/`Job`); storage knows nothing about HTTP; the API never scrapes in-process.

---

## 9. Scaling

### 9.1 Today

| Measure | Value (2026-12-01) |
|---|---|
| Companies | 738 (317 OK, 166 failed, 99 blocked, the rest without a usable source) |
| Jobs | 42.5 k stored, 38.6 k active |
| Database | ~580 MB SQLite (WAL) |
| Job folders | 2.2 GB under `data/jobs/` |
| HTTP cache | 4.6 GB under `data/cache/` |
| Throughput | bounded by politeness, not CPU: ~1 req/s per domain, 12 companies in flight across two lanes |

The binding constraint is the per-site request rate, not the machine. More companies mostly
means more *domains*, which parallelise well.

### 9.2 Scaling steps, in order of effort

1. **More parallelism on one machine (config only).** Raise `LANE_CONCURRENCY` in
   `api/scheduler.py` and `chunk_minutes`. Distinct domains don't slow each other down; the same
   domain is still rate-limited.
2. **Postgres instead of SQLite.** Removes the single-writer limit and lets several machines
   share one database. Work needed:
   * full-text search in [`api/query.py`](code/backend/jobhunt/api/query.md) uses SQLite FTS5
     (`jobs_fts` + triggers, migration `7c1f0e2a9b10`) → replace with a Postgres `tsvector`
     column + GIN index (the migration already skips FTS on non-SQLite);
   * `scrape._PERSIST_LOCK` can then go (it only exists for SQLite);
   * `JSON` columns map to `JSONB`; everything else is portable SQLAlchemy.
3. **Several worker machines.** Already in place: run state lives in the DB; liveness uses the
   heartbeat when the worker is on another host; resume works from any host. Still needed:
   * run the **scheduler tick in exactly one place** (or guard chunk planning with a DB lock,
     e.g. `SELECT … FOR UPDATE SKIP LOCKED` on a queue table) so two machines don't plan the same
     companies;
   * per-domain rate limits are per process today; for many workers, move them to a shared
     store (e.g. Redis token buckets) and keep host cool-downs there instead of
     `host_cooldowns.json`;
   * move `data/jobs/` to object storage (S3-compatible); `files_dir` already stores a relative
     path, so only the base location changes. The HTTP cache can stay per machine.
4. **A real queue.** At hundreds of thousands of companies, replace "planner picks a chunk →
   spawn a process" with a durable queue (one message per company, visibility timeout = the
   per-company time limit). The per-company checkpoint already makes each company an independent,
   idempotent unit of work, so this is a transport change, not a redesign.

### 9.3 Things that keep it cheap

* Incremental detail fetching (Workday): after the first full run only new or recently posted
  jobs get a detail request.
* Conditional requests (`ETag`/`Last-Modified`) and the detail cache.
* `updated_at` moves only on real changes, so the feed — and any downstream re-embedding or
  re-matching — handles only what changed, not the 38 k jobs re-seen every day.

---

## 10. Failure handling at a glance

| Failure | Detected by | Handling |
|---|---|---|
| Site rate-limits | 429/503 | Host pause + delay doubling + scheduler cool-down; partial results kept |
| Site blocks (403, bot wall) | Error text / status | `BLOCKED`, retried weekly by the planner |
| Adapter bug / schema change | Exception | `FAILED` with reason; others continue; failure backoff |
| Fetch looks broken | Count collapse / partial flag | Jobs not closed; note in coverage |
| Worker dies | pid / heartbeat | Interrupted → resumed (§7) |
| DB busy | SQLite busy_timeout | Writer waits up to 60 s |
| Two scrapes overlap | `launcher.lane_busy` / `active_runs` | Second one refused (409) |

---

## 11. Policy and safety

* No logins, no captcha or bot-wall bypass, no stealth or IP rotation. LinkedIn, Naukri, Indeed
  and Glassdoor are never scraped.
* The User-Agent names the tool (`JOBHUNT_USER_AGENT`).
* Scraped HTML/SVG/JS files are served by the API as inert plain text with a sandbox CSP, so
  nothing scraped can run on the API's origin.
* The API has **no authentication** today (it runs on localhost). Before exposing it to the
  matching service over a network, put it behind an API key or a private network (see
  [integration.md](integration.md#security)).
