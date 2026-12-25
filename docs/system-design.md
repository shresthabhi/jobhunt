# System design

How the jobhunt backend is put together, why it is built this way, how it survives
being stopped, and how it can grow. For table-level detail see
[database-design.md](database-design.md); for the contract other services use, see
[integration.md](integration.md); for every file and function, see [code/](code/backend/jobhunt/README.md).
The design of job matching and the reasons behind it are in
[designs/job-matching.md](designs/job-matching.md).

---

## 1. What this system is (and is not)

**It is** a job-scraping backend. It keeps an up-to-date, de-duplicated copy of the job postings
of ~740 companies (mostly Indian tech companies), straight from each company's own careers site
or applicant tracking system (ATS: the software companies use to publish jobs, such as
Greenhouse, Workday or Lever).

**It also** stores uploaded resumes, reads each one with an LLM (on request, from the Resumes
page), and **matches jobs to a resume**: it scores every active job against one resume
with fixed rules and a small local embedding model, no LLM call (§5). The user starts a match
for one resume at a time.

**It is not** a product for job seekers. Onboarding users, suggestions, application tracking
and saved searches belong to a **separate service** that reads jobs from this one through
[`GET /feed/jobs`](integration.md). (Tracking and saved searches existed here earlier and were
removed on 2026-12-01.) The feed stays the contract for that service, whether or not it uses
the matches made here.

```mermaid
flowchart LR
    subgraph this["jobhunt (this repo): scraping backend + resume matching"]
        S[Scheduler + scrape workers] --> DB[(SQLite<br/>jobs, companies, runs,<br/>resumes, match runs)]
        S --> FILES[/data/jobs/ files/]
        DB --> API[FastAPI]
        FILES --> API
        API -->|starts| M[Match process<br/>one resume at a time]
        M <--> DB
        M <--> EMB[(data/embeddings.db<br/>title + requirements vectors)]
    end
    WEB((Company careers sites<br/>and ATS APIs)) -->|polite HTTP / headless browser| S
    API -->|GET /feed/jobs| MATCH[Matching service<br/>users, suggestions]
    API -->|/jobs, /runs, /resumes, /matches...| CONSOLE[Admin console<br/>frontend/]
```

Ground rule everywhere: **nothing is guessed**. A field the source doesn't state is stored as
`NULL`; a company that can't be scraped gets a status and a reason. (Matching estimates a
job's years band when the posting states none; that estimate is stored only with the match
result, labelled with its source, and never written to the `jobs` row.)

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
| Resumes | [`resume/`](code/backend/jobhunt/resume/README.md), [`api/resumes.py`](code/backend/jobhunt/api/resumes.md) | Stores uploaded resume files; on request, one LLM call reads a resume into facts and inferred fields (`resume_profiles`) |
| Matching | [`matching/`](code/backend/jobhunt/matching/README.md), [`api/matches.py`](code/backend/jobhunt/api/matches.md) | Scores every active job against one resume in a child process, using `scoring.yaml`; stores runs, results and first matches (§5) |
| Admin console | [`frontend/`](code/frontend/README.md) | React pages to browse jobs, watch scraping health, upload resumes and view matches |

---

## 3. Processes: who runs where

```mermaid
flowchart TB
    subgraph API["API process (uvicorn jobhunt.main:app)"]
        R[HTTP routers]
        T["one-minute tick (APScheduler thread)<br/>1. recover dead runs (scrape and match)<br/>2. start next queue chunks"]
    end
    T -->|spawn: python -m jobhunt.scrape ...| W1["scrape worker<br/>lane 'fast' (8 companies at once)"]
    T -->|spawn| W2["scrape worker<br/>lane 'slow' (4 at once)"]
    R -->|POST /scrape| W3[manual scrape worker]
    CLI["make scrape / make resume"] --> W4[CLI scrape worker]
    R -->|"POST /resumes/{id}/matches<br/>spawn: python -m jobhunt.matching --run id"| MW["match process<br/>(one at a time)"]
    W1 & W2 & W3 & W4 --> DB[(SQLite, WAL mode)]
    MW --> DB
    MW --> EMB[(data/embeddings.db)]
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
* **Match runs are separate processes too** (`python -m jobhunt.matching --run <id>`), started
  the same way, in their own OS session. Only one match runs at a time, for any resume (§5.5).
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

## 5. Job matching

A **match run** scores every active job against one extracted resume and stores the ranking. It
uses fixed rules and a local embedding model (`BAAI/bge-small-en-v1.5` through `fastembed`, on
the CPU); there is no LLM call. The user starts a run for one resume from its page in the
console; nothing starts match runs on a schedule. Code: [`matching/`](code/backend/jobhunt/matching/README.md);
endpoints: [`api/matches.py`](code/backend/jobhunt/api/matches.md); tables:
[database-design.md §3.8–3.12](database-design.md#38-resume_profiles--uploaded-resumes).

### 5.1 The scoring config

* Every number and word list the scoring uses lives in **`scoring.yaml`** at the repo root
  (path: `JOBHUNT_SCORING_CONFIG_FILE`), edited by hand: the four weights, tier bars, the
  shortlist bar, rescale cut-offs, recency bands, experience penalties and fallbacks, title word
  lists, requirements heading patterns, the skill dictionary and the embedding model
  ([root-files.md](code/root-files.md#scoringyaml)).
* [`matching/config.py`](code/backend/jobhunt/matching/config.md) reads it at the start of every
  run (no cache, so an edit needs no restart) and checks it with a strict pydantic model:
  unknown or missing keys, values out of range, weights not adding up to 1, `low >= high`,
  patterns that do not compile. A problem raises `ConfigError` with a message that names the key,
  for example `weights: must add up to 1, got 1.1`. `POST /resumes/{id}/matches` returns it as
  a 400 and creates no run. There are no defaults to fall back on. `GET /scoring-config` runs
  the same check so the page can show a problem before the click.
* The checked config is turned into canonical JSON (sorted keys, no spaces) and hashed with
  SHA-256. `match_configs` stores each distinct config once: the JSON and the file's raw text,
  comments included. Each run points at its hash, so it is always known which numbers produced
  a ranking, even after the file has changed.

### 5.2 Steps of a run

[`matching/run.py`](code/backend/jobhunt/matching/run.md) runs in the child process. Each step
writes a short `match_runs.stage` text (for example `embedding titles 640/26425`) and commits,
so the page can show progress. [How a job is scored](scoring-flow.md) draws steps 2–7 as one
diagram with the numbers from `scoring.yaml` and walks one job through them.

| Step | What happens |
|---|---|
| 1. Resume and config | Loads the resume's extracted facts and computed years, and the config stored for the run (by hash, so editing the file during a run changes nothing). Fails if the resume has no titles to match |
| 2. Title score | One query loads every active job's id, title, `sort_date` and stated years (no descriptions). Each title is normalised to a core title and a level word ([`text.py`](code/backend/jobhunt/matching/text.md)). Each distinct core title is scored once against each resume title (word overlap plus embedding similarity); the best resume title wins and is stored as `matched_resume_title` |
| 3. Shortlist | Jobs whose title score is below `shortlist.min_title_score` are dropped and not stored |
| 4. Requirements | Descriptions are loaded for shortlisted jobs only. The requirements section is cut out by heading patterns (else the first `fallback_chars` of the description). **Keyword score:** the dictionary skills found in it, each weighted by how the resume shows that skill (used in a job, in a project, or only listed), summed and divided by max(skills found, `min_skill_count`); null when the text names no dictionary skill. **Embedding score:** the best cosine between the requirements text and the resume's experience entries, rescaled; null when the resume has no experience entries or the text is empty. The two are blended with `keyword_weight`, or either is used alone; 0 when both are null |
| 5. Recency | From the job's age in days on the match day (`jobs.sort_date`: the posted date, else the day first seen) |
| 6. Experience | The job's years band, from the first source that has one: `stated` (the `jobs` columns), `description` (years written in the text), `title_level` (the title's level word), `similar_titles` (median band of the closest active job titles, compared with the title vectors already in memory from step 2), else `unknown`. The resume's years are scored against the band |
| 7. Tier and score | Tier A, else B, if the title, requirements and experience scores all meet that tier's bars; otherwise C. The score is the weighted sum of the four scores and sorts jobs inside a tier |
| 8. New tags | From `match_first_seen` (§5.4) |
| 9. Save | All `match_results` rows, the run's new `match_first_seen` rows and its counts in one transaction; status `ok` |

A run that fails part-way leaves no results, because they are written only in step 9. Vectors
it embedded before failing are already stored, so the next run does not embed them again.

### 5.3 Run states

```mermaid
stateDiagram-v2
    [*] --> queued: user starts a match (config checked, no other run active)
    queued --> running: child process claims the run
    running --> ok: step 9 committed
    running --> failed: error, SIGTERM or Ctrl-C (error text kept)
    queued --> failed: process found dead (error 'interrupted')
    ok --> [*]
    failed --> [*]
```

A `running` run whose process is found dead is also marked `failed` with error `interrupted`
(§5.5). Failed runs are never restarted on their own; the user starts a new one.

### 5.4 Match days, first matches and "new"

* **Match day:** every run belongs to the date it was created, in the backend machine's local
  time. A day can hold any number of runs. The **day's result** is the latest `ok` run of that
  resume and day; it is worked out when read, not stored.
* **Reason:** `config_change` when the latest earlier `ok` run of the same resume on the same
  day used a different config hash; otherwise `manual`.
* **Matched** means tier A or B in an `ok` run. A job is **new** for a resume on the day of the
  first `ok` run that matched it, and never again for that resume, even if it drops out and
  comes back. `match_first_seen` holds one row per resume and job, inserted at that first match
  and never updated.
* Each result row carries two tags, set in step 8: **new in run** (this run is the job's first
  match) and **new in day** (the first match was on this run's match day, in this run or an
  earlier one that day). Tier C rows get neither.
* "New on day D" (`GET /resumes/{id}/new?day=D`) is a query on `match_first_seen`, joined to
  the result row of the run that first matched each job, so it still lists a job that a later
  run that day dropped.
* Trade-off: the record is permanent. A run with an experimental config that matches many jobs
  marks them all as seen for that resume. To experiment without that, upload the resume again
  and run on the new row.

### 5.5 The child process and recovery

* [`matching/launcher.py`](code/backend/jobhunt/matching/launcher.md) `start`, under a lock:
  checks the config, refuses if any run is `queued` or `running` with a live process, writes the
  `match_configs` row (if the hash is new) and a `queued` `match_runs` row, then starts
  `python -m jobhunt.matching --run <id>` in its own OS session (as scrape workers are) and
  stores its pid. Output goes to `data/logs/match-<id>.log`. The API returns 202; the page polls
  `GET /matches/{run_id}` every 2 seconds.
* **One match at a time, for any resume.** Two runs would compete for the CPU while embedding.
  A second start gets 409 with the sentence
  `a match is already running: resume <id>, run <id> (<stage or status>)`.
* **Liveness:** the `Popen` handle when this API process started the child; otherwise the
  stored pid, whose command line must contain `jobhunt.matching` (the scrape check, with the
  module name changed). A row with no pid yet counts as alive for its first minute. There is no
  host check, so one database must not be used by two backends on different machines at once.
* **Recovery:** a `queued` or `running` run with no live process is marked `failed`, error
  `interrupted`. This is checked at API start-up (always); by the one-minute tick, next to
  scrape recovery (only when `JOBHUNT_AUTO_RESUME` is on); and whenever `GET /matches/{run_id}`
  or `GET /resumes/{id}/matches` reads the run, so a page never waits on a dead run.
* The child writes to `jobhunt.db` while scrape workers may also write; WAL mode and the 60 s
  busy timeout cover it, as for scrapes.

### 5.6 Vectors

* Scoring code uses two interfaces in [`matching/vectors.py`](code/backend/jobhunt/matching/vectors.md):
  `Embedder` (texts → unit-length vectors) and `VectorStore` (`get`, `put`, `get_or_embed`,
  `all`, `nearest`). `make_embedder` and `make_store` are the only places that name the
  concrete classes, so a vector database later is one new class and one branch there.
* **Embedder today:** `FastEmbedEmbedder`, the model named in `scoring.yaml`. Its files (about
  64 MB) download on first use into `JOBHUNT_FASTEMBED_CACHE`.
* **Store today:** `SqliteVecStore`, in **`data/embeddings.db`** (`JOBHUNT_EMBEDDINGS_DB`),
  separate from `jobhunt.db`. One sqlite-vec `vec0` table per kind and model, for example
  `vec_title_bge_small_en_v1_5` and `vec_requirements_bge_small_en_v1_5`, with a text key and
  a cosine-distance vector. It is opened with the `sqlean.py` package, because the local
  Python's `sqlite3` cannot load extensions.
* **Keys:** a title vector is keyed by the core title; a requirements vector by the SHA-256 of
  the exact text embedded (cut to `requirements_max_chars`). A vector is stored once and reused
  by every later run and every resume; only missing keys are embedded. Requirements are
  embedded only for shortlisted jobs. Nothing is deleted; the file can be deleted at any time
  and the next run embeds again.
* **Time** (2026-12-15, 55,467 active jobs, laptop CPU): a first run with an empty
  `embeddings.db` took about 3.5 minutes (26,425 distinct titles and about 1,500 requirement
  texts embedded); later runs take about 6 seconds.

---

## 6. Scheduling

Configured in `config.yaml` → `schedule` (window, timezone, chunk size). The planner
([`planner.py`](code/backend/jobhunt/planner.md)) ranks companies from their history in
`company_runs`:

| Order | Who | Why |
|---|---|---|
| first | not scraped successfully for 48 h+ | starvation guard |
| group 0 | fast and healthy | most jobs per minute |
| group 1 | slow but healthy | mid-day |
| group 2 | failed last time | late, after hosts have recovered |
| skipped | no adapter, paused (`adapters/paused.yaml`), done today, host cooling down after a 429/503, failure backoff (1, 2, 4… ≤ 7 days), BLOCKED and tried within 7 days, tried twice today | don't waste requests |

A chunk is about `chunk_minutes` of *estimated* work (median of the company's last five
durations). When a chunk ends, the next is planned from fresh numbers within a minute. The window
end is soft: a running chunk finishes, the rest carries over and, being stale, moves up tomorrow.
The tick compares against the wall clock every minute, so a laptop that slept simply continues.

---

## 7. Politeness and resilience

| Concern | Mechanism |
|---|---|
| Don't hammer a site | ~1 request/s per registrable domain; 3 s for Workday's shared hosts. Back-off is per domain, except Oracle: per customer host |
| Site says "slow down" (429/503) | Pause that whole host (`Retry-After` if sent, else 30/60/120 s), double its delay for the rest of the run; if it asks for > 5 min, give up on it this run. The host is put on cool-down for the scheduler (`data/scrape/host_cooldowns.json`) |
| Site asks for a browser check (Cloudflare challenge) | Never bypassed or retried. After 4 in a row the host is left alone for an hour; companies not reached are put off, not failed |
| Repeat requests | Disk cache under `data/cache/http/` (listings 1 h, job details 72 h); stale entries are revalidated with `ETag` / `Last-Modified` (`304` reuses the copy) |
| A board that never ends | Paging stops on a natural end (empty page, no new ids, reported total); a 1000-page guard only against sites that repeat pages forever. No caps on jobs |
| Hung company | Per-company time limit (see §4) |
| Broken fetch looks like closures | Closing skipped when the adapter is partial or the count collapsed (< 50 %) |
| Detail requests skipped | Storage keeps the previously stored description/dates instead of blanking them |
| Bot walls / captchas / logins | Never bypassed. Company is tagged `BLOCKED` with the reason |
| robots.txt | Configurable (`crawl.respect_robots_txt`); currently off by the owner's decision |

---

## 8. Resuming after a stop

**Goal:** if the backend (or the machine) stops in the middle of a scrape, the scrape continues
from where it stopped — without redoing finished companies and without duplicating anything.

### 8.1 The pieces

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

### 8.2 Run states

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

### 8.3 What happens when…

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

### 8.4 Why it's safe to redo the in-flight company

The company that was mid-scrape when the process died is simply scraped again:

* jobs are upserted on `(company_name, job_id)` — no duplicates;
* `persist_company` is one transaction — a company's jobs are either all saved or not at all;
* a job first saved by the dead attempt is not "new" again (its `new_job_events` row exists);
* the disk HTTP cache makes the repeated requests cheap (most are cache hits).

The one gap: if the process dies *between* `persist_company` committing and `record_company`
committing (milliseconds), that company's jobs are saved but it is scraped once more on resume.
That is harmless for the same reasons.

---

## 9. Modularity: where to extend

| You want to… | Do this | Touches nothing else because… |
|---|---|---|
| Support a new ATS | Add `backend/jobhunt/adapters/<name>.py` with a class that has `name`, `can_handle`, `fetch_jobs`, `normalize` (+ a recorded fixture test) | The registry discovers modules automatically |
| Support one odd careers site | Add `adapters/custom_configs/<slug>.yaml` (`type: json`, `browser`, `cards`, `table`) | Config-driven adapters read it at run time |
| Fix a wrong platform/token for a company | `adapters/overrides.yaml` | Applied when building the company reference |
| Add companies | New CSV in `data/input/`, then `python -m jobhunt.seed <csv>` | Seeding is idempotent on name |
| Add an API surface | New router module in `api/`, include it in `main.py` | Routers share only the DB session dependency |
| Feed another system | Read `GET /feed/jobs` | The feed is the stable contract; internals can change |
| Change scheduling policy | `config.yaml` (window, chunk size), constants in `planner.py` | Planner is a pure function of history + now |
| Move to Postgres | `JOBHUNT_DATABASE_URL` + see §10 | SQLAlchemy models are portable; only search is SQLite-specific |
| Tune matching | Edit `scoring.yaml`, start a new match | Read at the start of every run; the run records the config it used |
| Use a vector database for matching | A new `VectorStore` class in `matching/vectors.py` and a branch in `make_store` | Scoring code calls only the `Embedder` and `VectorStore` interfaces |

Layering rule: adapters know nothing about the database (they get a `CompanyRef`, return
`RawJob`/`Job`); storage knows nothing about HTTP; the API never scrapes or matches in-process.

---

## 10. Scaling

### 10.1 Today

| Measure | Value (2026-12-01) |
|---|---|
| Companies | 738 (317 OK, 166 failed, 99 blocked, the rest without a usable source) |
| Jobs | 42.5 k stored, 38.6 k active |
| Database | ~580 MB SQLite (WAL) |
| Job folders | 2.2 GB under `data/jobs/` |
| HTTP cache | 4.6 GB under `data/cache/` |
| Throughput | bounded by politeness, not CPU: ~1 req/s per domain, 12 companies in flight across two lanes |
| Match run (2026-12-15, 55.5 k active jobs) | first run ~3.5 min (embeds every title), later runs ~6 s; ~2,300 result rows per run |

The binding constraint is the per-site request rate, not the machine. More companies mostly
means more *domains*, which parallelise well.

### 10.2 Scaling steps, in order of effort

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

### 10.3 Things that keep it cheap

* Incremental detail fetching (Workday): after the first full run only new or recently posted
  jobs get a detail request.
* Conditional requests (`ETag`/`Last-Modified`) and the detail cache.
* `updated_at` moves only on real changes, so the feed — and any re-embedding or re-matching by
  its consumers — handles only what changed, not the 38 k jobs re-seen every day.
* Match runs embed only texts not stored before (§5.6): a title or requirements text is
  embedded once per model and reused by every later run and resume. Requirements are embedded
  only for shortlisted jobs.

---

## 11. Failure handling at a glance

| Failure | Detected by | Handling |
|---|---|---|
| Site rate-limits | 429/503 | Host pause + delay doubling + scheduler cool-down; partial results kept |
| Site blocks (403, bot wall) | Error text / status | `BLOCKED`, retried weekly by the planner |
| Adapter bug / schema change | Exception | `FAILED` with reason; others continue; failure backoff |
| Fetch looks broken | Count collapse / partial flag | Jobs not closed; note in coverage |
| Worker dies | pid / heartbeat | Interrupted → resumed (§8) |
| DB busy | SQLite busy_timeout | Writer waits up to 60 s |
| Two scrapes overlap | `launcher.lane_busy` / `active_runs` | Second one refused (409) |
| Bad `scoring.yaml` | `matching/config.py` check | 400 naming the key; no run created |
| Match process dies | pid check (start-up, tick, reading the run) | Run `failed`, error `interrupted`; not restarted (§5.5) |
| Two matches overlap | `matching.launcher.active_run` | Second one refused (409) |

---

## 12. Policy and safety

* No logins, no captcha or bot-wall bypass, no stealth or IP rotation. LinkedIn, Naukri, Indeed
  and Glassdoor are never scraped.
* The User-Agent names the tool (`JOBHUNT_USER_AGENT`).
* Scraped HTML/SVG/JS files are served by the API as inert plain text with a sandbox CSP, so
  nothing scraped can run on the API's origin.
* Matching runs on the local machine and sends nothing out; the only network use is the
  one-time download of the embedding model. A resume leaves the machine only when it is
  extracted: the file is sent to the LLM provider named in `JOBHUNT_RESUME_MODEL`.
* The API has **no authentication** today (it runs on localhost). Before exposing it over a
  network (to the outside service that reads the feed, or to serve resumes and matches), put it
  behind an API key or a private network (see [integration.md](integration.md#security)).
