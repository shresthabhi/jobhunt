# jobhunt: Hosting on Hetzner and Preparing for a Candidate Matching Portal

* **Author:** abhinav_github
* **Date:** 2026-12-07 (corrected 2026-12-08)
* **Follow-up sessions:** [brainstorm_backlog.md](brainstorm_backlog.md)

> **Corrections on 2026-12-08.** Three statements in the first version were wrong or incomplete, and are fixed below:
> 1. Only Workday skips detail requests for jobs whose description is already stored. The other 14 detail-fetching adapters rely only on the 72-hour HTTP cache.
> 2. Scheduled scrapes cache listing pages for 1 hour (`--cache-ttl 3600`, `scrape.py:362`). The 12 hours is only `PoliteClient`'s default.
> 3. Your personal `filters:` do **not** limit what gets scraped. Adapters read only the `scrape:` section. `filters:` apply only when the frontend sends `profile=true` (`api/query.py:262`).
>
> The job count is also updated from 57.6k to 62,453.

## Overview

jobhunt is a single-user job scraper today. It has a FastAPI backend, a SQLite database (62,453 jobs from 738 companies as of 2026-12-08), and a React frontend. The plan is to:

1. fix the slow Jobs page (4–5 seconds on first open),
2. move everything, scraper included, to one Hetzner server with 4 GB RAM and 40 GB disk,
3. build a separate candidate portal for 100–500 users. An LLM reads each job and each resume **once** to pull out structured fields. Then a rule engine (later perhaps an ML model) scores resume–job pairs and suggests jobs to apply for.

This brief answers seven questions:

1. Why is the frontend slow?
2. What does the Hetzner box need?
3. Should the database move to Postgres?
4. What is missing for matching?
5. Should matching share the backend or run separately?
6. Is the system ready for 100, 200 or 500 users?
7. Is the code modular?

It ends with one ranked list of fixes.

**How far to trust this.** Seven independent reviewers read the code; none of them ran it. No query plans, timings, memory use or token counts were measured. Every number below is an estimate. I spot-checked these claims against the code and they hold:

* the list query uses `select(Job)` (`api/query.py:180`)
* the sort uses `posted_date IS NULL` (`api/query.py:285`)
* the `jobs` table has three indexes (`models.py:62-77`)
* the scheduler starts inside the API (`main.py:20-24`)
* Chromium is launched with no arguments (`adapters/generic_browser.py:110`)

## Analysis

### Biggest risks first

1. **The API has no authentication and both ports are public.**
   * `docker-compose.yml` publishes ports 8000 and 5180 on every network interface.
   * Anyone who finds the server can start or cancel scrapes, export all jobs, and read the full feed.
   * This is the first thing to fix, before anything else goes on a public server.
2. **The scheduler lives inside the API process.**
   * APScheduler starts in FastAPI's startup hook. Child-process handles are kept in module memory (`api/launcher.py:36-37`).
   * Running the API with two workers, or starting a second API process, would start two schedulers.
   * So the API can't scale past one worker until the scheduler runs as its own process.
3. **Chromium shares 4 GB with everything else.**
   * Each scrape process keeps one Chromium open for its whole run. The slow lane runs 4 companies at once and the fast lane runs 8.
   * `html_cards.py` can also open the browser.
   * Docker gives containers only 64 MB of shared memory (`/dev/shm`) by default, which is a known cause of Chromium crashes.
   * No container has a memory limit. A browser spike can make the kernel kill the API instead of the scraper.
4. **Adapters read scrape settings straight from the config file.** *(Corrected 2026-12-08: this is a hidden dependency, not a leak of personal settings into scraping.)*
   * Five adapters (Workday, Eightfold, Oracle HCM, Phenom, SuccessFactors) call `load_user_config()` themselves to read `scrape.countries`. They read only the `scrape:` section.
   * Your personal `filters:` apply only when the frontend sends `profile=true` (`api/query.py:262`). They never change what gets scraped.
   * The real problems are smaller:
     * nothing passes settings to adapters, so the dependency on `config.yaml` is hidden
     * `_profile_clauses` (`api/query.py:141-171`) holds one global profile, which can't serve portal users
5. **Disk use has no upper limit.**
   * Each job description is stored up to five times:
     * DB columns
     * full-text index
     * `job.json`
     * `description.txt/.html`
     * `raw_response.json` / `page.html`
   * The HTTP cache (`crawl/polite.py`) checks expiry when it reads a file but never deletes expired files. That's where the 5.5 GB comes from.
   * Scheduled scrapes cache listing pages for 1 hour (`scrape.py:362`) and detail pages for 72 hours (`crawl.detail_cache_hours`).
   * **Only Workday avoids repeat detail requests.** Before each company, `scrape.py:100-115` builds `known_ids`: the job IDs that already have a stored description. Only `adapters/workday.py:352` checks it. The other 14 adapters that fetch detail pages request every job's page again once its 72-hour cache entry expires:
     * `phenom`, `smartrecruiters`, `eightfold`, `oracle_hcm`, `successfactors`
     * `darwinbox`, `workable`, `zoho_recruit`, `peoplestrong`, `ripplehire`
     * `pyjamahr`, `custom_json`, `html_cards`, `generic_browser`

     This costs disk (the cache holds whole response bodies), requests, and 429 risk.
   * Logs are never rotated.
   * At the current rate, the 40 GB disk fills up before memory runs out.
6. **There's no scoring contract yet.** Nobody has written down:
   * the score scale
   * whether a location or experience mismatch removes a job or only lowers its score
   * how missing values count
   * what explanation the candidate sees
   * which source wins when the LLM's extracted experience or salary disagrees with what the scraper already stored
7. **Postgres is not just a change of URL**, even though the comment in `db.py:1` says so. See the SQLite vs Postgres section below.

### Q1: Why the Jobs page takes 4–5 seconds

Most likely first. All of these are inferred from the code; confirm with `EXPLAIN QUERY PLAN` and request timing.

1. **The list query loads entire rows.**
   * `select(Job)` reads `description_text`, `description_html` and the attachments column for every candidate row (about 13 KB per job).
   * The response schema then throws them away.
   * `api/analytics.py` already avoids this by selecting only the columns it needs.
2. **No index can serve the default sort.**
   * `ORDER BY posted_date IS NULL, posted_date DESC, id DESC` doesn't match `ix_jobs_active_posted`.
   * So SQLite sorts every active row in full to find the top 50. Each of those rows carries its large description.
   * The columns the query filters on (`is_active`, `first_seen_at`, `updated_at`) sit *after* the descriptions in the table layout. SQLite has to step past the description data to reach them.
3. **`/jobs/facets` runs six GROUP BY queries over the whole table, with no filter, on every page load** (`api/jobs.py:63-77`).
   * Four of them (`city`, `workplace_type`, `employment_type`, `source_platform`) have no index that covers them.
   * The answer only changes after a scrape, yet it's never cached.
4. **The "new since last visit" badge is a second full `/jobs` request** (`Jobs.tsx:41-45`). It repeats the count and the sort, and there's no index on `first_seen_at`.
5. **A separate COUNT query runs on every page request** (`api/query.py:289`).
6. **The frontend runs the Vite development server** (`frontend/Dockerfile`).
   * It compiles modules on first request.
   * React StrictMode mounts components twice in development.
   * All six pages are imported up front (`App.tsx`).
   * This adds to the first load. The backend items above probably account for most of the 4–5 seconds.

There's no "N+1" query problem (one query per row) in the list endpoint.

**Decided for the sort (2026-12-08):**
* Add a never-empty sort column: `sort_date = COALESCE(posted_date, date(first_seen_at))`, as a VIRTUAL generated column. The database runs SQLite 3.51.0, which supports this.
* Index it as `(is_active, sort_date, id)`.
* Still open: 9,493 of 62,453 jobs (about 15%) have no posted date. Most were first seen in the November backfill, so with this rule they'd sort as one clump on that date. The UI also has to tell "first seen" apart from "posted". Session 1 of [brainstorm_backlog.md](brainstorm_backlog.md) covers both.

### Q2: Hosting on 4 GB / 40 GB

**Layout: one server, separate processes, each with its own memory limit.**

* **Caddy** handles HTTPS and serves the built frontend as static files. It forwards `/api` to the backend. Node does not run in production.
* **Admin API.** One uvicorn worker until the scheduler is split out, then two. Reachable only from localhost or behind owner-only login.
* **Scheduler.** Its own container. Set `JOBHUNT_SCHEDULER_ENABLED=false` on the API.
* **Scrape processes.**
  * Chromium limited to one browser with at most two pages open at once.
  * `shm_size: 512m` (or `--disable-dev-shm-usage`).
  * A container memory limit around 1 GB, and low CPU priority.
  * Run browser-based companies in one lane only, outside the portal's busy hours.
  * Better still, start Chromium for each batch and close it afterwards.
* **Portal API and extraction worker.** Separate processes, with a cap on concurrent LLM calls and a spending cap.

**Memory estimate:** about 2.3–2.5 GB in normal running on SQLite, or about 2.7–2.9 GB with Postgres. Add 2 GB of swap or zram as a safety margin. The real risk is two lanes running Chromium at the same time.

**Disk plan (target under 20 GB used):**

| Item | Today | Plan |
|---|---|---|
| OS + Docker images | — | 6–8 GB. The Playwright image is the largest; dropping Node saves about 1 GB |
| `jobhunt.db` | 746 MB | Keep. Allow 3 GB of headroom |
| `data/cache` | 5.5 GB | Don't copy it to the server. Extend Workday's "skip if description is stored" check to all adapters (fix 8a) so most detail pages are never cached. Add a nightly delete of expired files; keep it under 1 GB |
| `data/jobs` | 4.1 GB | Make per-job folders optional and turn them off on the server (the DB is the source of truth), or compress raw files and keep them only for jobs that failed to parse |
| DB backup file | 569 MB | Move it off the server |
| `data/scrape` logs | 480 MB | logrotate: keep 14 days, compressed |

Backups: a nightly `sqlite3 .backup` (or `pg_dump`), copied with restic to a Hetzner Storage Box. Test one restore.

### Q3: SQLite or Postgres

**Stay on SQLite for now.** Give the portal its own database file, so the scraper stays the only process writing `jobs.db`. Once the list query is fixed, SQLite in WAL mode can serve reads for 100–500 users at a few requests per second.

**Move to Postgres when any of these happens:**

* Writers start waiting close to the 60-second `busy_timeout`.
* User actions (saves, applications, score updates) have to share a database with scrape writes.
* The portal or the scraper moves to a second server.
* You need pgvector or heavy concurrent analytics.

**What breaks if you switch without preparation:**

* **Search.** Search uses SQLite FTS5 (`MATCH`, `bm25()`, `snippet()`) set up by triggers in a migration. On Postgres, the code falls back to unranked `ILIKE '%term%'` scans over full descriptions. The fallback is silent, and slow.
* **Feed order.** The change feed depends on SQLite's single write lock to make `updated_at` follow commit order. Postgres lets two transactions commit in a different order from their timestamps, so the feed could skip rows. It needs a sequence column or an outbox table.
* **Missing pieces.** No Postgres driver is in `pyproject.toml`, and no tests run against Postgres.

**When you do switch:**

* Keep `jobs.id` values unchanged.
* Add a `tsvector` column with a GIN index for search.
* Add a feed sequence column (or outbox table) in commit order.
* Keep the SQLite file as a read-only rollback for a week.
* Expect about 300–500 MB more memory use.

### Q4: What is missing for the matching platform

**Data model (none of it exists):**

| Table | Purpose |
|---|---|
| `users` | Accounts, with a deleted-at date for account deletion |
| `resumes` | Who uploaded it, content hash, upload time |
| `resume_extractions` | LLM output, schema version, model, prompt hash |
| `job_extractions` | Keyed on the job's id and its existing `content_hash`, so the LLM only reruns when the job text changes |
| `job_skills` | (skill, job): a lookup from each skill to the jobs that need it |
| `match_scores` | Keeps only the top ~200 jobs per user, with the reasons. About 100k rows, not 28.8 million pairs |
| `user_feedback` | Saved, applied, dismissed. These events become the training labels later |

**Fields to extract:**

* canonical skills (each required or optional)
* normalized title and role family
* seniority
* years of experience
* education
* domain
* locations and workplace preference
* salary expectation (resume side)

You must decide for each field whether the LLM or the scraper's existing value wins.

**Normalization you'll need, and keep up:**

* a skill list with synonyms (the main ongoing cost)
* a title taxonomy
* canonical locations
* experience bands
* salary currency and period

Each must be versioned, so a change triggers a known re-extraction.

**Use the existing change feed (`/feed/jobs`)** so only new or changed jobs go to the LLM. Things to fix on the way:

* The job `content_hash` includes the HTML markup, so a formatting-only change looks like a new job. Hash the text you send to the LLM.
* `include_description=false` still reads the descriptions from the database.
* `FeedItem` reuses the UI's `JobSummary` schema. Give it its own versioned schema.
* The feed has no service-to-service authentication.
* Jobs at companies whose scrapes keep failing stay marked active forever. Add a freshness rule based on `last_seen_at`.

**Evaluation:**

* No labels exist, so an ML model can neither be trained nor checked yet.
* Ship a rule-based score first:
  * hard gates on location, experience and workplace
  * weighted skill overlap, optionally weighting rare skills more
* The existing `filters` plus `_profile_clauses` is already a one-user rule matcher you can generalize.
* Hand-label 200–500 resume–job pairs as a test set.
* Log feedback from day one.
* Track how many of the top 10 suggestions are relevant, and how often users apply.

**Extraction cost (estimate):**

* Backfilling all 62.5k jobs at 1.5–3k input tokens each is about 95–190 million tokens.
* Limiting it to active jobs cuts that.
* Resumes add very little.
* Set rate and budget caps before the backfill.

### Q5: Same backend or separate

**Recommendation: one repository with shared library code, but separate processes.**

* The **portal API** is public.
* The **extraction and matching worker** runs in the background.
* The **admin and scraper API** stay private.

The portal gets its own database file (or schema). It reads jobs through `/feed/jobs`, or by opening `jobs.db` read-only. The matcher should not import `jobhunt.models` directly. No Redis, no message queue, no microservices.

**Why separate:**

* The portal is public and holds personal data; the scraper is a private admin tool.
* LLM work comes in bursts and is slow, so a crash or out-of-memory kill there stays contained.
* The feed contract already exists.
* Postgres can later be adopted for the portal alone.

**Counter-arguments:**

* You keep a second copy of job data that lags by 1–6 minutes.
* More memory, more deploy steps and two backups, all for a single developer.
* No transactions that span both databases.

These costs are real but smaller than mixing public and admin access in one process.

**Before separation works**, four things must be done:

1. move the scheduler out of the API
2. add feed authentication and a dedicated feed schema
3. separate scrape coverage from your personal config
4. add a feed ordering guarantee, if you move to Postgres

### Q6: Readiness for 100, 200 and 500 users

The number of users isn't the limit: 500 users is a few requests per second at peak. What's missing is the features, plus the shared 4 GB. **None of the three tiers is ready today:** there are no accounts, no login, no per-user data and no deletion.

* **100 users** needs:
  * login, with admin routes closed
  * HTTPS behind Caddy
  * a production frontend build
  * the list query and facets fixes
  * Chromium limits
  * user, resume and match tables
  * deletion that also removes a user's extractions
  * off-server backups

  SQLite is fine at this tier.
* **200 users** adds:
  * the scheduler in its own process, so the API can run two workers
  * cached facets
  * rate limits on login, upload and the LLM queue

  Postgres becomes the safer choice if users write to the same database as the scraper.
* **500 users** adds:
  * top-K matches computed in advance instead of scanning 62.5k jobs per request
  * a bounded LLM worker with retries

  If Chromium keeps running out of memory, move the scraper to a second small server or to an 8 GB box.

"Active user" and "ready" still need numbers before these tiers can be load-tested, for example a 95th-percentile response time target, uploads per hour, and monthly LLM spend.

### Q7: Is the code modular?

**Moderately.**

**What works:**

* About 35 adapters, none of which touches the database. That's the cleanest boundary in the code.
* `crawl/`, `planner.py`, `checkpoint.py` and `storage.py` each do one job.
* The change feed is a clean way for other services to read jobs.

**Coupling that will hurt as it grows:**

1. Adapters open `config.yaml` themselves for `scrape.countries`, instead of the runner passing them settings. The query code also holds one global personal profile.
2. Process control (scheduler, launcher) living under `api/`, with its state held in memory.
3. SQLite-only search, and a feed that relies on SQLite's commit order.
4. `FeedItem` reusing the UI's `JobSummary` schema.
5. `storage.py` does four jobs: upserts, closing missing jobs, file writes and feed timestamps. The file writes happen outside the DB transaction, so files and database can disagree.
6. No service layer; routers build queries directly.
7. Around 30 hand-written TypeScript types in `frontend/src/lib/api.ts` that could be generated from OpenAPI.
8. Module-level caches with no size limit.

**The docs have drifted from reality:**

* The README says about 500 companies; the code has 738.
* The system design says 42.5k jobs; the database has 62,453.
* The documented disk use adds up to 7.4 GB; the real figure is 11 GB.

### Contradictions and how to get around them

* **Rich matching vs no per-pair LLM cost.**
  * Run the LLM once per job and once per resume, mapping both onto one shared vocabulary.
  * Score with skill overlap and gates.
  * Optionally add a small local embedding model. 384 dimensions for every job is about 88 MB, compared with numpy, with no vector database.
* **28.8 million pairs vs 4 GB.** Never build the full pair table.
  * Apply the gates in SQL first.
  * Use the `job_skills` lookup.
  * Recompute a user's top-K only when their resume changes, or when a job sharing their skills arrives.
* **Fresh scraping vs a fast portal on one box.**
  * Give the scraper a hard memory limit and low CPU priority, so the kernel kills or slows the scraper, not the API.
  * Start Chromium per batch.
  * Pause browser scraping when memory runs low.
* **Keeping raw data vs 40 GB.**
  * Treat `description_text` in the database as the source for re-extraction, and raw files as a size-limited cache.
  * Cost: some old adapter bugs can no longer be replayed from saved HTML.
* **Matching resumes vs not holding personal data.**
  * Extract in memory, then throw away the resume text and file; keep only the structured profile.
  * That profile is still personal data. You still need an account, a delete button and rate limits, just less to protect.

**Ideal final result.** The scraper is the only writer of jobs, and the change feed is the only way jobs leave it. The LLM turns each job and each resume into the same compact structured profile once, and again only when the content changes. Matching is set intersection and gates over a skill lookup, computed when data changes, with no LLM calls at request time. The portal reads facets and top-K lists computed in advance, so it stays responsive while the scraper runs inside a memory-limited box. All of this fits in under 4 GB of RAM and 20 GB of disk, with no new infrastructure.

## Goals vs. Non-Goals

* **In-Scope Goals**
  * Jobs page first load under 1 second.
  * Running the scraper, admin API, portal API and extraction worker on one 4 GB / 40 GB Hetzner server, with memory limits and a disk budget.
  * A clear decision on SQLite vs Postgres, with the triggers for revisiting it.
  * A matching design: data model, extraction schema, rule-based score, and a feedback log for later ML.
  * Login, separation of each user's data, and deletion for portal users.
  * Separating scrape coverage from personal preferences.
  * Skipping detail requests for already-stored jobs in all adapters, enabled per adapter only after its job IDs pass the ID tests in fix 8a.
* **Out-of-Scope Non-Goals**
  * LLM scoring of individual resume–job pairs.
  * Training an ML ranking model before labels exist.
  * Redis, message queues, read replicas, microservices or Kubernetes.
  * More than one server, unless Chromium out-of-memory kills force it.
  * Full privacy compliance work (GDPR/DPDP paperwork) beyond accounts, deletion and minimal retention.
  * Job coverage outside India (for now).
  * Choosing the scoring model (rules plus unsupervised ML, embeddings possible). It belongs to a later design; this brief only covers the inputs that model will need.

## Alternatives Weighed

* **Per-pair LLM scoring.** Rejected by author: too costly. It would also mean up to 28.8 million calls at 500 users.
* **ML ranking model now.** Rejected: there are no labels to train or test it. Collect feedback first.
* **Migrate to Postgres now.** Rejected for now: it breaks FTS5 ranked search and weakens feed ordering, and costs about 400 MB of RAM with no current trigger. Revisit when a trigger in Q3 fires.
* **Build matching inside the existing backend process.** Rejected: it mixes a public, personal-data surface with a private admin tool. Nothing in the code stops the matcher from importing scraper internals, and LLM bursts would compete with the API for memory.
* **Separate scraper server now.** Deferred: measure memory first, then move the scraper only if Chromium causes out-of-memory kills.
* **Redis or job-queue infrastructure.** Rejected: unnecessary for one developer at a few requests per second.
* **Several uvicorn workers before splitting out the scheduler.** Rejected: each worker would start its own scheduler.
* **Keep raw per-job folders and the unbounded HTTP cache on the server.** Rejected: they repeat what's in the database and fill the 40 GB disk.
* **Exact counts for every broad filter.** Rejected: cached or approximate counts ("1,000+") are acceptable.
* **Discard the resume after extraction (reviewers' proposal).** Rejected by author: resumes are kept, so the system can re-extract after a schema change, and so future models can use the full text, without asking users to upload again. Cost accepted: more sensitive data on the server, so the resume files need encryption at rest, a retention rule and a delete path.
* **Build login, per-user data and deletion now.** Deferred by author until before the portal goes live. Condition from review: the tables must carry `user_id` ownership and delete cascades from the first migration, because adding them later means changing every portal table and query.
* **Decide the scoring method now.** Deferred by author: scoring will be a mix of rules and an unsupervised ML model, with embeddings possible but undecided. Condition from review: the extraction schema and the feedback log can't wait, since extraction costs LLM money and fixes which inputs any future model can use.

## Key Decisions & Staging for Next Steps

**Decisions carried forward:**

1. SQLite stays. The portal gets its own database file. The scraper is the only writer of `jobs.db`.
2. The portal API and the extraction/matching worker are separate processes in the same repository. They read jobs through the change feed.
3. Matching: one LLM extraction per job and per resume, top-K stored per user, feedback logged from day one. The scoring method comes later; see decision 7.
4. One Hetzner server: Caddy, separate containers with memory limits, Chromium limited and recycled.
5. **The portal is India-only for now** (author decision, 2026-12-07).
   * `scrape.countries: ["India"]` stays as it is.
   * *(Corrected 2026-12-08)* `scrape:` and `filters:` are already separate sections, and adapters read only `scrape:`. Your own filters can't shrink the portal's job pool. What's left is the hidden file read inside five adapters, so fix 11 drops to a small cleanup.
   * Revisit if the portal expands beyond India.
6. **Resumes are kept, and login and deletion come before go-live** (author decision).
   * From the first portal migration: a `user_id` column on every user-owned table, `ON DELETE CASCADE` to extractions, scores and feedback, and resume files stored outside `data/jobs` with encryption at rest.
   * The delete endpoint and login can wait, but must exist before the first real user. Add them to a go-live checklist.
   * Resumes count toward the 40 GB disk: about 200 KB × 500 users ≈ 100 MB. That's small, but it has to be in the backups.
7. **The scoring model comes later** (author decision): rules plus an unsupervised ML model, embeddings possible.
   * Risk: an unsupervised model (for example clustering or embedding similarity) has no built-in measure of being right. Without labels you can't tell whether a change to the model made results better or worse. A hand-labelled set of 200–500 pairs and the feedback log stay necessary, even if neither is used for training.
   * What can't wait: the extraction schema (it decides what every later model can see) and the feedback log (labels can't be collected after the fact).
   * Store each extraction's raw JSON with its schema version, and keep `description_text`, so a new model can re-extract or embed without re-scraping.
   * If you use embeddings: 62.5k jobs × 384 dimensions is about 96 MB in numpy, small enough for a single process. pgvector becomes a reason to move to Postgres only beyond a few hundred thousand vectors, or if you need filtered vector search inside SQL.

**Ranked fixes (most impact for least effort first):**

1. Bind ports 8000 and 5180 to localhost. Put Caddy with HTTPS in front. Close the admin, export and feed routes to everyone but you. *Small effort; blocks going public.*
2. Replace `npm run dev` with `vite build` served by Caddy. Lazy-load the pages. *Small effort.*
3. List query:
   * skip the description columns with `load_only` or `defer` (`api/query.py:180`)
   * make the default sort use an index, by storing a non-null sort key or adding an index that matches `(is_active, posted_date IS NULL, posted_date DESC, id DESC)` (`api/query.py:285`)
   * check the result with `EXPLAIN QUERY PLAN`

   *Small effort.*
4. Compute facets and totals after each scrape, or cache them for 5–10 minutes and clear the cache when a scrape finishes. *Small effort.*
5. Make the "new since last visit" count cheap: index `(is_active, first_seen_at)` and use a count endpoint that doesn't sort. *Small effort.*
6. Add request timing middleware, slow-query logging and a `/healthz` endpoint. *Small effort.*
7. Chromium and container settings:
   * `shm_size`
   * a slow-lane limit of 1–2
   * `mem_limit` on each container
   * swap
   * `init: true`
   * `exec uvicorn`, so shutdown signals reach the server
   * a fixed hostname

   *Small effort.*
8. Disk: delete expired cache files, make per-job folders optional, rotate logs, move the backup off the server, set up restic to a Storage Box. *Small to medium effort.*

   8a. *(Added 2026-12-08)* Move Workday's `known_ids` skip (`adapters/workday.py:352`) into shared adapter code, so all 15 detail-fetching adapters skip jobs whose description is already stored. Add a refresh rule, so edited descriptions don't stay stale forever. This cuts requests, 429s and cache growth at the source. *Medium effort; designed in session 2 of [brainstorm_backlog.md](brainstorm_backlog.md).*

   **8a gate: test job IDs before turning the skip on for any adapter (critical).**

   *Why.* The skip trusts the job ID completely. Two failures are possible:
   * **Unstable ID:** the same job gets a new ID next run. It looks new and is fetched again. This wastes requests but loses nothing.
   * **Reused or colliding ID:** two different jobs get the same ID, or a new job gets an old job's ID. The skip then treats the new job as "already stored". It never gets its own description, it shows the old job's text, and nothing reports an error. This silent data loss is why the gate is mandatory.

   *What the code does today (checked 2026-12-08).* Three ID rules are risky:
   * **`generic_browser`** works out the job ID only *after* the detail page is fetched (`adapters/generic_browser.py:480-481`). It uses the page's JSON-LD `identifier`, then the first run of 4+ digits in the URL path, then a hash of the URL. The listing step has `source_id=None`. So the skip has no ID to check before deciding whether to fetch, and a listing-time ID could differ from the one storage saves.
   * **The URL-digits rule** (`re.search(r"(\d{4,})", path)`) takes the *first* 4+ digit number in the path. On a URL like `/careers/2026/12345-engineer`, every job would get ID `2026`. That's a collision.
   * **`html_cards`** (`adapters/html_cards.py:292-298`): when a job has no ID and no URL of its own, it falls back to a hash of `title|location`. Two openings with the same title and city collide. A title edit changes the ID.

   *Test steps.* All must pass before the skip is enabled for an adapter or company:
   1. **The listing ID matches the stored ID.** For each adapter, a unit test takes recorded fixtures and checks that the ID available at listing time equals the `job_id` that `normalize()` saves, for every job. If they can differ, as in `generic_browser` today, the skip stays off for that adapter until the ID rule is changed to use listing data only.
   2. **No duplicates within one run.** Within a single listing, no two entries may share an ID. Assert this in the shared skip code at runtime: if duplicates appear, fetch details for all of them and log a warning.
   3. **Stable across runs.** Compare two consecutive scrapes of the same company, from recorded fixtures or two live runs a day apart. Count jobs whose title, location and URL are unchanged but whose ID changed. The target is zero. A non-zero count marks the adapter as unstable (wasteful, but safe).
   4. **Audit the existing database.** For companies on these adapters, query `jobs` for:
      * IDs that look like years (`^(19|20)\d{2}$`) or other short numbers
      * fallback hash IDs (`h` followed by 16 hex characters)
      * one ID whose stored `source_url` doesn't match the URL in the current listing

      Any hit is a likely collision; fix that company's config or ID rule first.
   5. **Runtime safety net, kept permanently.** Before skipping, compare the listing's title, location and URL with the stored row for that ID. If any differ, fetch the detail page anyway and log an `id_mismatch` event against the company. This turns a silent collision into a visible log line, and it doubles as the "listing changed" refresh trigger.
   6. **Opt-in rollout.** Each adapter gets a `skip_known_details` flag, off by default. Turn it on for an adapter only after steps 1–4 pass for it. For `html_cards` and `generic_browser`, turn it on per company config, not for the whole adapter. Track `id_mismatch` counts on the scrape health page.

   *Done when:* tests 1–3 run in `backend/tests/` for every adapter with the flag on, the audit query in step 4 is saved as a script with zero unexplained hits, and the safety net in step 5 is in the shared skip code.

   **Step 4 audit results (run 2026-12-08 on 62,453 jobs).** Script: `backend/jobhunt/tools/audit_job_ids.py`. Run it with `uv run python -m jobhunt.tools.audit_job_ids`. It is read-only and exits with 1 when the collision checks find anything. The run flagged 241 jobs, all at specific companies; no adapter as a whole is unsafe. (The first count, 262, included the 21 Ameriprise rows that turned out to be already closed.)

   | Check | Jobs | Where | Meaning for the skip |
   |---|---|---|---|
   | Year taken as ID from the URL | 0 | — | The `\d{4,}` rule hasn't caused a collision yet. It's still a latent risk, so test 1 must cover it |
   | Hash ID while all jobs share one URL (hash of title + location) | 110 | `html_cards`: Datamatics 30, Fleetx 19, Chalo 15, HyperVerge 12, BillDesk 9, Manastu 8, Blowhorn 8, CarTrade 7, AXISCADES 2 | Same title + city = one row. A title edit = new ID. **Keep the skip off** until these pages give a real ID |
   | ID is a title, a title slug, a label, or a card position | 130 | `html_cards`: Tracxn 41, Nitor 23 (`1-section`, `2-section`…), TO THE NEW 17, Talentica 15, Aprecomm 11, Magicbricks 10, Xpressbees 6, TakeMe2Space 3; E2E Networks 2; Zerodha 2 | **Nitor is the dangerous one:** IDs are card positions, so when a job is removed, every later card's position moves and so does its ID. With the skip on, those jobs would keep the wrong descriptions. Slugs and labels collide when two openings share a title. **Keep the skip off** |
   | One posting stored twice under two ID formats, both active | 1 | `html_cards` Xpressbees (its IDs are title text) | Covered by the label row above |
   | One posting re-keyed; old row already closed (informational) | 21 | `workday` Ameriprise: `3776` (first seen 2026-12-01) and `R26_3776` (from 2026-12-05), same URL | **Investigated 2026-12-08; already healed.** See the note below the table |
   | ID only on the detail page (not in the URL) | 4,566 | `generic_browser`: Jio 2,699, ServiceNow 898, Arm 481, Optum 285, Renesas 108, SAP 74, Boeing 8, Internshala 7, E2E 6 | Confirms the concern above: the skip can't check these IDs at listing time. For `generic_browser`, key the skip on the job URL (a `known_urls` set) or change the ID rule to come from the URL |
   | Same title + location reappeared under a new risky-shaped ID within 3 days | 1 | Tanla (hash ID) | Very little unstable-ID churn so far. A broader version of this check showed 3,270 cases at ATS adapters (Wipro, NTT DATA, EXL…), but those are companies reposting jobs under new requisition IDs, not adapter bugs |

   **Ameriprise investigation (2026-12-08).**
   * *Cause.* Ameriprise is the only Workday tenant whose requisition IDs contain an underscore (`R26_3776`); 36 jobs have one.
     * Run 79 (2026-12-01 11:12) ran before commit `07c3709` (2026-12-01 13:55 -0500). It used a work-in-progress `_req_id` that cut the ID at the *last* underscore. `Lead_R26_3776-1` became `3776`.
     * The committed rule prefers `bulletFields` when it matches the URL tail, so it returns `R26_3776`. I confirmed this against the stored listing JSON. `test_req_id_from_listing` (`tests/test_workday_fallbacks.py:70`) already covers this exact case.
     * Both rows' raw listings are identical (`bulletFields: ["R26_3776"]`). Only the code changed.
   * *Current state.* Run 390 (2026-12-08) closed the 32 old rows. 31 numeric-ID rows and 1 underscore row are inactive. 35 active rows use the correct IDs, and 18 of them have descriptions. Correction: the earlier statement in this brief that none of these rows had descriptions was a snapshot taken before that run.
   * *Leftover harm.* Each re-keyed job was recorded as "new" twice in `new_job_events`, once on 12-01 and again on 12-05/12-08. The change feed also emitted 31 jobs that later "closed". A portal reading the feed would have seen them appear and disappear. No action is needed now, but it shows how an ID-rule change produces a burst of fake new and closed jobs.
   * *Lesson for fix 8a.*
     * An ID-rule change re-keys every affected job at that company. The "close missing jobs" rule cleans up only on the next successful run. Ameriprise needed 7 days because of repeated 429 errors.
     * With the skip on, the new-format rows would be treated as unknown and fetched, which is safe. The real danger would be a rule change that maps *different* jobs onto old IDs.
     * Rule: run this audit before and after any change to an adapter's ID logic, and add a fixture test for each new ID shape, as `R26_3776` already has.

   **What the audit can't see:**
   * Collisions that already happened. The table holds one row per ID, so two jobs that collapsed into one leave no trace. Only the runtime check in step 5 catches those.
   * Whether IDs stay stable between two live runs. That's test 3.

   **Result for rollout:**
   * The ATS adapters with real requisition IDs show no collision signal; any skip-related bug there would show up in tests 1–3. These are Greenhouse-style APIs, Workday apart from the Ameriprise re-key, SuccessFactors, Oracle HCM, Phenom, SmartRecruiters, Eightfold, RippleHire, Zwayam, Workable and Zoho.
   * Turn the skip on for those first.
   * Keep `html_cards` and `generic_browser` off, except per company after a fix.
   * Ameriprise needs no fix: the old numeric-ID rows were already closed on 2026-12-08 (see the investigation above).
9. Move the scheduler and launcher out of `api/` into their own process. *Medium effort.*
10. Run migrations as a manual step before deploy, after taking a backup. *Small effort.*
11. Have the runner pass `scrape:` settings to adapters instead of each adapter opening `config.yaml`, and move personal `filters:` to a per-user record when the portal arrives. *Small effort; lower priority after the 2026-12-08 correction.*
12. Write the scoring contract and extraction schema, including which source wins for each field. *A decision, not code.*
13. Build the portal: magic-link login, user, resume, extraction and score tables, a delete-my-data action, rate limits. *Medium to large effort.*
14. Extraction worker driven by the feed: its own hash of the text sent to the LLM, schema versions, budget caps. Give `FeedItem` its own schema and add feed authentication. *Medium effort.*
15. Rule-based scorer using the `job_skills` lookup, keeping the top-K per user. Feedback logging and a labelled test set. *Medium effort.*
16. Postgres, only once a trigger from Q3 fires. *Large effort.*
17. Later: TypeScript types generated from OpenAPI, a service layer, splitting `storage.py`, updating the docs' numbers.

**Open questions you still need to answer:**

1. *(Deferred to the scoring-model design)* What score scale will you use, are location and experience hard filters or soft penalties, and what explanation does the candidate see?
2. How are suggestions delivered: a ranked list, alerts or an email digest? Are closed jobs removed from a user's list?
3. **Needed before the extraction backfill:** which fields get extracted, and which source wins for each one (LLM or scraper)?
4. What numbers define "active user" and "ready"?
5. How do the admin console and the portal authenticate? *(Must be answered before go-live)*
6. On the server, what happens to the `config.yaml` filters and the 09:00–18:00 America/New_York scrape window? The window fits a laptop in the US, not a server scraping Indian job boards.
7. When does a job at a company that keeps failing to scrape stop counting as active?
8. *(Before go-live)* How long do you keep a resume after a user goes inactive, and does deleting an account also delete the resume file from backups?
