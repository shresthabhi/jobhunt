# Database design

Where the data lives, what every table and column means, how rows change over time, and why the
indexes are what they are. Models: [`backend/jobhunt/models.py`](../backend/jobhunt/models.py)
([explained](code/backend/jobhunt/models.md)). Migrations: [`backend/alembic/versions/`](../backend/alembic/versions/)
([explained](code/backend/alembic/README.md)).

---

## 1. Storage at a glance

| Store | Location | What | Why there |
|---|---|---|---|
| Relational DB | `data/jobhunt.db` (SQLite, WAL mode) — or any SQLAlchemy URL in `JOBHUNT_DATABASE_URL` | Companies, jobs (all normalised fields + descriptions), run history | Queryable, transactional, one file to back up |
| Job folders | `data/jobs/{company_slug}/{job_dir}/` | `job.json`, `description.txt/.html`, `raw_response.json` (the untouched source), `page.html`, `attachments/` | Audit trail: exactly what the site returned, kept out of the DB |
| HTTP cache | `data/cache/http/` | Response bodies + `ETag`/`Last-Modified` | Cheap re-runs and resumes; revalidation |
| Discovery output | `data/discovery/` | `raw/{slug}.json`, `network/{slug}.json`, `discovery_results.csv`, `adapter_coverage.csv` | Evidence for why a company has the platform/status it has |
| Run artefacts | `data/scrape/` | `live/run_{id}.json` (live progress), `new_jobs/run_{id}.csv`, `scrape.log`, `api_scrape.log`, `host_cooldowns.json` | Ops visibility |

The database is the source of truth for *current state*; the folders are the source of truth for
*what was fetched*. `jobs.files_dir` links a row to its folder (relative to `data/`, so the data
directory can move).

SQLite settings (set on every connection in [`db.py`](../backend/jobhunt/db.py)):
`foreign_keys=ON`, `journal_mode=WAL` (readers never block the writer), `busy_timeout=60000`
(a second writer waits up to 60 s instead of failing with "database is locked").

---

## 2. Entity-relationship diagram

```mermaid
erDiagram
    companies ||--o{ jobs : "posts"
    companies ||--o{ company_runs : "attempted in"
    scrape_runs ||--o{ company_runs : "has one row per company"
    scrape_runs ||--o{ run_errors : "logs"
    scrape_runs ||--o{ new_job_events : "first saw"
    jobs ||--o{ new_job_events : "first seen in"
    jobs ||--|| jobs_fts : "indexed by (SQLite FTS5)"

    companies {
        int id PK
        string name UK
        string slug UK
        string detected_platform
        string board_token
        string status
        datetime last_success_at
    }
    jobs {
        int id PK
        int company_id FK
        string company_name
        string job_id
        string role_title
        date posted_date
        text description_text
        bool is_active
        datetime first_seen_at
        datetime last_seen_at
        datetime updated_at
    }
    scrape_runs {
        int id PK
        string kind
        string trigger
        string status
        json planned
        int pid
        string host
        datetime heartbeat_at
        int resume_count
    }
    company_runs {
        int id PK
        int run_id FK
        int company_id FK
        string status
        int jobs
        bool complete
        int jobs_new
        int jobs_continuing
        int jobs_closed
        float duration_s
    }
    run_errors {
        int id PK
        int run_id FK
        string company_name
        text error
    }
    new_job_events {
        int id PK
        int run_id FK
        int job_pk FK
    }
```

All timestamps are **naive UTC** (`util.utcnow()`); convert at the edges.

---

## 3. Tables

### 3.1 `companies` — who we scrape

One row per company. Three groups of columns, kept separate on purpose so corrections are
auditable:

| Column | Meaning |
|---|---|
| `id`, `name` (unique), `slug` (unique) | Identity. `slug` names the folder under `data/jobs/` |
| `sector`, `technology_focus`, `website`, `careers_url` | From the input CSV |
| `csv_platform`, `csv_board_token`, `csv_api_endpoint`, `csv_verification_status`, `csv_confidence`, `csv_notes` | **What the input CSV claimed** (never overwritten by scraping) |
| `detected_platform`, `board_token`, `api_endpoint`, `evidence`, `checked_at`, `correction` | **What discovery observed live**, the evidence for it, and where it disagreed with the CSV |
| `adapter_tag`, `status`, `error`, `last_note`, `last_run_at`, `last_success_at`, `last_job_count` | **Latest scrape outcome**, written by each run's checkpoint |

`status` values: `OK`, `FAILED`, `BLOCKED` (from scraping); `NEEDS_BROWSER`, `NO_CAREERS_PAGE`,
`EXTERNAL_BOARD_ONLY`, `NO_OPEN_JOBS`, `NO_ADAPTER` (from discovery/triage). Manual fixes to the
platform/token live in `adapters/overrides.yaml`, not in this table, so a re-discovery can't
silently undo them.

### 3.2 `jobs` — the product

One row per posting, unique on **`(company_name, job_id)`** where `job_id` is the source's own
id (or a stable hash when the source has none). Every scraped field is nullable: unknown is
`NULL`, never a guess.

| Group | Columns |
|---|---|
| Identity | `id` (PK, used by the API and the feed), `company_id` → companies, `company_name`, `job_id` |
| Role | `role_title`, `department`, `team`, `employment_type` |
| Dates | `posted_date` + `posted_date_raw`, `closing_date` + `closing_date_raw` (the raw text is kept whenever a date was parsed or deliberately not parsed) |
| Location | `location_raw` (as shown), `city`, `state`, `country`, `workplace_type` (remote/hybrid/onsite) |
| Requirements | `experience_raw`, `experience_min_years`, `experience_max_years` |
| Pay | `salary_raw`, `salary_min`, `salary_max`, `salary_currency`, `salary_period` — only when the posting states it |
| Content | `description_text`, `description_html` (scraped HTML: sanitise before rendering) |
| Links | `apply_url`, `source_url`, `source_platform`, `files_dir`, `attachments` (JSON list of `{url, name, file, sha256, size}` or `{url, file: null, error}`; `file` points into the shared `data/attachments/` store, one copy per distinct file) |
| Change detection | `content_hash` (SHA-256 of the normalised job; a different hash = the posting was edited) |
| Lifecycle | `first_seen_at`, `last_seen_at`, `is_active`, **`updated_at`** |

**`updated_at`** is the change-feed cursor. It moves when a job is created, its content changes,
it closes or it reopens — *not* when it is merely seen again. It is stamped right before the
company's transaction commits (after a flush has taken SQLite's write lock), so ordering by
`(updated_at, id)` matches commit order. See [integration.md](integration.md).

#### Lifecycle of a job row

```mermaid
stateDiagram-v2
    [*] --> active: first seen (new_job_events row, updated_at set)
    active --> active: seen again, unchanged (last_seen_at only)
    active --> active: content changed (fields + content_hash + updated_at)
    active --> closed: missing from a COMPLETE, non-collapsed fetch (is_active=false, updated_at)
    closed --> active: seen again (reactivated, updated_at)
```

Jobs are **never deleted**; closed jobs keep their data. Fields that come from per-job detail
requests (`description_*`, `posted_date`, `closing_date*`) are not blanked when a run skipped the
detail request — the stored value is kept (`storage.KEEP_IF_MISSING`).

### 3.3 `scrape_runs` — one row per run

| Column | Meaning |
|---|---|
| `kind` | `scrape`, `discover`, or `import` (manual browser capture) |
| `trigger` | `cli`, `api`, `schedule` (or `test`) |
| `scope` | Human label: company names, `batch 3/9`, or `auto fast: 12 companies, ~10 min` (the `auto <lane>:` prefix tells the scheduler which lane owns it) |
| `started_at`, `finished_at` | |
| `status` | `running` → `done` / `failed` / `interrupted` / `cancelled` |
| `companies_attempted/ok/failed`, `jobs_seen/new/updated/closed` | Running totals, incremented per company by the checkpoint |
| `planned` | JSON list of company ids the run must cover — the resume plan |
| `options` | JSON `{concurrency, cache_ttl}` reused when resuming |
| `pid`, `host`, `heartbeat_at` | Who is working on it and their last sign of life (every ~30 s) |
| `resume_count` | How many times it was picked up again (auto-resume stops at 5) |

### 3.4 `company_runs` — one row per company per run (the checkpoint)

Unique on `(run_id, company_id)`. Written by `checkpoint.record_company` the moment a company
finishes. It serves three purposes:

1. **Resume:** a resumed run skips companies that already have a row.
2. **Planning:** the planner's estimates, backoff and staleness come from the last 5 rows.
3. **Health analytics:** `/analytics/scrape` and the Scrape health page.

Columns: `adapter`, `platform`, `status` (OK/FAILED/BLOCKED), `jobs`, `jobs_new`, `jobs_closed`,
`duration_s` (awake time — the monotonic clock pauses during sleep), `requests`, `error`,
`started_at`, `finished_at`, `source` (`run` = recorded live; `snapshot` / `log` / `log_timed` =
backfilled for runs from before this table existed).

Per-company outcome (migration `e3b8f1c4a7d2`; NULL on older rows and on failed companies),
served by `GET /runs/{id}` as `companies`:

| Column | Meaning |
|---|---|
| `complete` | True = the adapter read the whole board (full); False = partial. Jobs are only closed after a complete fetch |
| `jobs_new` | Job ids not stored before |
| `jobs_continuing` | Open jobs seen again |
| `jobs_reactivated` | Closed jobs seen again (reopened) |
| `jobs_updated` | Seen-again jobs whose content changed (overlaps continuing/reactivated) |
| `jobs_closed` | Open jobs missing from a complete fetch |
| `jobs_listing_only` | Jobs stored without a detail request: already known, older than a detail window, or the host asked us to slow down |
| `closing_skipped` | Why missing jobs were not closed even though the fetch succeeded (partial, or a collapse to <50%) |

### 3.5 `run_errors` — what went wrong

One row per failed company per run (plus run-level errors such as "run interrupted"). Used by
`GET /runs/{id}` and the company detail view.

### 3.6 `new_job_events` — what was new in which run

One row per job the first time it is seen, with the run id. Powers `GET /jobs?run_id=…` and
`data/scrape/new_jobs/run_{id}.csv`.

### 3.7 `jobs_fts` — full-text search (SQLite only)

An FTS5 *external-content* virtual table over `role_title, company_name, department,
location_raw, description_text` (Porter stemming, diacritics removed). Three triggers keep it in
sync: insert, delete, and update **of those five columns only** — so the frequent
`last_seen_at` updates don't re-index anything. Ranking weights titles 10×, company 4×,
department 2× ([`api/query.py`](code/backend/jobhunt/api/query.md)).

---

## 4. Indexes and why

| Index | Columns | Serves |
|---|---|---|
| `uq_jobs_company_jobid` | `jobs(company_name, job_id)` unique | Upsert / de-duplication |
| `ix_jobs_active_posted` | `jobs(is_active, posted_date)` | Default job list (active, newest first) |
| `ix_jobs_analytics` | `jobs(is_active, country, posted_date, company_name, role_title, department, experience_min_years, experience_max_years)` | Covering index: `/analytics` never reads the large description pages |
| `ix_jobs_updated` | `jobs(updated_at, id)` | Change feed keyset pagination |
| `ix_jobs_company_id` | `jobs(company_id)` | Per-company counts |
| `uq_company_runs_run_company` | `company_runs(run_id, company_id)` unique | One checkpoint per company per run |
| `ix_company_runs_company_finished` | `company_runs(company_id, finished_at)` | Planner history, incremental hints |
| `ix_company_runs_finished_at`, `ix_company_runs_run_id` | | Health analytics by day / by run |
| `ix_run_errors_run_id`, `ix_new_job_events_run_id`, `ix_new_job_events_job_pk` | | Per-run lookups |

---

## 5. Transactions and consistency

* **Per company, one transaction** for its jobs (`storage.persist_company`): all of a company's
  inserts/updates/closures commit together or not at all.
* **Then one transaction** for its checkpoint (`checkpoint.record_company`): company status,
  `company_runs` row, run totals, error row.
* Inside a worker, an `asyncio.Lock` serialises these saves; across processes, SQLite's single
  writer + `busy_timeout` serialises them.
* Job folders are written inside the company's save, before commit. A crash can leave a folder
  for a job whose row was rolled back; the next run rewrites it. Folders are never the source of
  truth for state.

---

## 6. Migrations

Alembic, in [`backend/alembic/versions/`](../backend/alembic/versions/). Chain (oldest first):

| Revision | Change |
|---|---|
| `1990aad19e76` | Initial schema |
| `2b82ed381b69` | `companies.correction` |
| `593948d62e44` | `jobs.attachments`, `jobs.content_hash`, `companies.last_note`, `scrape_runs.jobs_updated` |
| `7c1f0e2a9b10` | `jobs_fts` FTS5 index + triggers (SQLite only) |
| `8d2e4b6a1c30` | `ix_jobs_analytics` covering index |
| `a4c7d2e91f05` | `company_runs` |
| `c5f1a7d3e2b9` | Scraping-backend-only: drop `jobs.track_status/notes/applied_on` and `saved_searches`; add run checkpoint columns; add `jobs.updated_at` + `ix_jobs_updated` |
| `e3a9c4b7d2f1` | `jobs.sort_date` (VIRTUAL generated column: posted date, else day first seen) + `ix_jobs_active_sort`, `ix_jobs_active_first_seen`, `ix_jobs_facets` for the Jobs page |
| `e3b8f1c4a7d2` | `company_runs` outcome columns: `complete`, `jobs_continuing`, `jobs_reactivated`, `jobs_updated`, `jobs_listing_only`, `closing_skipped` |

```bash
make migrate                                        # apply all
cd backend && uv run alembic revision --autogenerate -m "describe change"
cd backend && uv run alembic downgrade -1           # undo the last one
```

Back up first: `sqlite3 data/jobhunt.db ".backup data/jobhunt.db.bak-<label>"` (consistent even
while the API is running, thanks to WAL).

---

## 7. Moving to Postgres

1. `pip install psycopg` (add to `pyproject.toml`), set
   `JOBHUNT_DATABASE_URL=postgresql+psycopg://…`, run `make migrate` on an empty database.
2. Replace FTS5: add a generated `tsvector` column over the same five fields with weights
   A/B/C/D, a GIN index on it, and switch the `q` branch of `api/query.py` to
   `websearch_to_tsquery` + `ts_rank` / `ts_headline`. Migration `7c1f0e2a9b10` already no-ops on
   Postgres.
3. Copy data table by table (companies → scrape_runs → jobs → company_runs → run_errors →
   new_job_events), then reset sequences.
4. Remove `scrape._PERSIST_LOCK` if you want parallel saves (Postgres has row-level locking).

Nothing else depends on SQLite.

---

## 8. Size and retention

As of 2026-12-01: ~580 MB database for 42.5 k jobs (descriptions dominate), 2.2 GB of job
folders, 4.6 GB of HTTP cache. Nothing is pruned automatically. Safe to delete at any time:
`data/cache/` (re-fetched as needed) and old `data/scrape/live/*.json` snapshots (history is in
`company_runs`). Not safe to delete: `data/jobhunt.db`, `data/jobs/`.
