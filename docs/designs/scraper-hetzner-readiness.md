# jobhunt Scraper Backend: Ready for a 4 GB Hetzner Server

*   **Author:** abhinav_github
*   **Status:** Proposed
*   **Date:** 2026-12-08
*   **Predecessor:** [concepts_brief.md](../../concepts_brief.md), [brainstorm_backlog.md](../../brainstorm_backlog.md) (sessions 1–4)

--------------------------------------------------------------------------------

## Overview

jobhunt scrapes job postings from 738 company career sites into a SQLite database (62,453 jobs on 2026-12-08) and serves them through a FastAPI backend and a React frontend. Today it runs only on a laptop. This design moves the **scraper backend** onto one Hetzner server (4 GB RAM, 40 GB disk) without running out of memory or disk, without exposing unauthenticated endpoints, and without wasting requests on job pages it already has.

It covers five pieces of work:

1. **Jobs page speed.** *Already implemented and applied:* commit `e050363`, migration `e3a9c4b7d2f1`. This design records it as the baseline.
2. **Detail-fetch skip.** Don't re-download a job's detail page when its description is already stored. A job-ID test gate must pass first, so the skip can't attach the wrong description to a job.
3. **Cache and raw-file policy.** Keep `data/cache` and `data/jobs` within a fixed disk budget.
4. **Server layout.** Run the scheduler as its own small process, and run scrapes in two runner containers: a fast lane, and a slow lane that holds Chromium. Give each container a memory limit. Put Caddy (HTTPS and static files) in front, and let nothing else listen publicly.
5. **Configuration boundaries.** The scrape runner (`scrape.py`) passes scrape settings to adapters, instead of each adapter reading `config.yaml` itself.

The candidate matching portal is **out of scope**. This design only leaves the scraper in a state the portal can later build on.

## The Problem

**1. The Jobs page took 4–5 seconds to open (solved).**
* **Cause:**
  * The default sort, `posted_date IS NULL, posted_date DESC`, couldn't use an index. SQLite sorted every active job, carrying about 13 KB of description text per row, to show 25 of them.
  * The filter dropdowns ran six GROUP BY queries over the whole table on every load.
* **Fix (implemented 2026-12-08):**
  * A generated `sort_date` column: `COALESCE(posted_date, date(first_seen_at))`.
  * Three indexes.
  * A list query that skips the description columns.
  * Dropdown counts cached until any job changes.
* **Measured on the real database:**

  | Request | First load before | First load after |
  |---|---|---|
  | `/jobs` | 4,586 ms | 17 ms |
  | `/jobs/facets` | 382 ms | 57 ms |
  | "New since last visit" count | 354 ms | 12 ms |

* **What remains:**
  * 9,493 jobs (15%) have no posted date. They now sort by the day they were first seen, but the UI doesn't say so.
  * 17 jobs have future posted dates from their sources (Cognizant, Zoho Recruit boards) and sort to the top.

**2. Detail pages are downloaded again and again.**
* Only the Workday adapter skips jobs whose description is already stored (`known_ids`, `adapters/workday.py:352`).
* The other 14 adapters that fetch detail pages request every job's page again once its 72-hour cache entry expires.
* The cost: wasted requests, more 429 "too many requests" responses, slower runs, and cache growth.

**3. Extending the skip to other adapters isn't safe yet.**
* The skip trusts the job ID. If two different jobs share an ID, the second never gets its own description and shows the first one's text. Nothing reports an error.
* The 2026-12-08 audit (`backend/jobhunt/tools/audit_job_ids.py`) found:
  * 110 `html_cards` jobs whose IDs are hashes of title + location, so two openings with the same title and city collide.
  * 130 jobs whose IDs are title slugs, labels or card positions. Nitor Infotech's `1-section`, `2-section` shift whenever a job is removed.
  * 4,566 `generic_browser` jobs whose ID exists only on the detail page, so it can't be checked before the fetch.
* The Ameriprise investigation showed that changing an adapter's ID rule gives every job at that company a new ID. The old rows are cleaned up only on the next successful run, which took 7 days there.

**4. Disk use has no upper limit.**
* `data/` holds about 11 GB:
  * `data/cache`: 5.5 GB of HTTP responses. `crawl/polite.py` checks expiry when reading a file but never deletes old files.
  * `data/jobs`: 4.1 GB of per-job raw files that duplicate what the database holds.
  * About 3 GB of old `jobhunt.db.bak-*` files.
* The server has 40 GB in total, and the OS and Docker images need 6–8 GB of it.

**5. The process layout won't fit a shared 4 GB server.**
* **Scheduler inside the API.** The scheduler starts inside the API process (`main.py:20-24`) and tracks running scrapes in module memory (`api/launcher.py:36-37`). A second API worker would start a second scheduler.
* **Chromium has no limits.** It runs inside scrape processes with no memory limit, and with Docker's 64 MB `/dev/shm` default, a known cause of crashes.
* **Open ports.** Ports 8000 and 5180 are published on all interfaces, with no authentication.
* **Development frontend.** The frontend is served by the Vite development server.
* **Automatic migrations.** Migrations run automatically when the container starts.
* **Laptop schedule.** The scrape window is 09:00–18:00 America/New_York, set for a laptop in the US.

**6. Adapters read the config file themselves.**
* Five adapters call `load_user_config()` to read `scrape.countries`:
  * Workday
  * Eightfold
  * Oracle HCM
  * Phenom
  * SuccessFactors
* The dependency is hidden, so tests have to patch file reads.
* Settings can't differ between the laptop and the server without editing the file.

## Goals

Each goal has a check that decides whether it's met.

1. **Jobs page stays fast on the server.** The first API response for `/jobs` and `/jobs/facets` is under 200 ms on the Hetzner box while a scrape is running. *Check:* request-timing log (see goal 9).
2. **Fewer detail requests.** On adapters with the skip turned on, detail requests per run fall to roughly the number of new jobs plus jobs due for refresh. *Check:* `company_runs.requests` per company, compared over a week before and a week after.
3. **No silent wrong descriptions.**
   * The skip is turned on only for adapters, or single companies, that pass the ID tests.
   * Every skipped job whose listing title, location or URL differs from the stored row is fetched again and logged as an `id_mismatch`.
   * *Check:* the tests in `backend/tests/`, the audit script reports no unexplained hits, and `id_mismatch` counts appear on the scrape health page.
4. **Disk stays within budget.**
   * On the server, `data/cache` stays under 1 GB, per-job raw folders are off, and total disk use stays under 20 GB.
   * *Check:* a nightly disk report and an alert at 80% full.
5. **Memory stays within budget.** Every container has a memory limit; the total is about 3 GB, with 2 GB of swap as a margin. If memory runs out, the kernel kills a scrape process, not the API. *Check:* `docker stats` while the browser lane runs, and no API restarts caused by running out of memory over two weeks.
6. **Nothing unauthenticated is public.**
   * Only Caddy listens on public ports (80/443). The API binds to localhost. Admin routes need authentication:
     * scrape control
     * export
     * feed
   * *Check:* scan the server from outside with `nmap`; a request without credentials gets 401.
7. **The API can run more than one worker.** The scheduler runs as its own process, so adding API workers never starts a second scheduler. *Check:* two API workers, one scheduler, and a scrape launched from the UI runs exactly once.
8. **Adapters get settings as arguments.** No adapter calls `load_user_config()`, and settings that differ per environment come from environment variables. *Check:* grep and tests.
9. **Problems are visible without SSH.**
   * Requests are timed, and slow queries are logged.
   * `/healthz` reports database access and how long ago the scheduler last reported in.
   * Disk use and a dead scheduler trigger an alert.

## Non-Goals

*   **The candidate matching portal.** No users, resumes, extraction, scoring, login for candidates, or feed contract changes.
*   **Moving to Postgres.** SQLite stays. The brief's triggers for switching haven't fired.
*   **More than one server.** A second machine is considered only if Chromium out-of-memory kills keep happening after the limits in this design.
*   **Redis, message queues, Kubernetes or a separate job runner.**
*   **New adapters or broader coverage.** Coverage stays India-only (`scrape.countries`).
*   **Fixing every unsafe ID rule.** This design makes the skip safe by keeping it off where IDs are unsafe. Fixing those companies' ID rules, for example Nitor's card positions, is follow-up work per company.
*   **Redesigning the frontend.** The only frontend changes are the production build, lazy-loaded pages, and labels for undated and future-dated jobs, if chosen in open question 1.

## Open Questions

Each will be asked one at a time while drafting the Technical Plan.

*   ~~**Q1a: How undated jobs are shown.**~~ **Decided 2026-12-08 (author): show `sort_date` exactly like a posted date, with no label.**
    * The API adds `sort_date` to `JobSummary`, and the list's date column shows `posted_date ?? sort_date`.
    * In the database, `posted_date` stays NULL. Feed and export are unchanged.
    * **Accepted risk, recorded on purpose.** On screen this departs from the project's "never guess" rule (`models.py` docstring, README data rules).
      * A job first seen in the 27 Nov backfill shows "27 Nov" even if the company posted it months earlier.
      * You can't tell a stated date from an inferred one without opening the job.
    * Rejected:
      * A grey "first seen" label (option A).
      * A tooltip on inferred dates (offered as a compromise).
*   ~~**Q1b: Future posted dates.**~~ **Decided 2026-12-08 (author): leave them as they are.**
    * 17 jobs carry posted dates after today, straight from their sources: 13 at Cognizant, plus Innefu Labs and Nucleus Software on Zoho Recruit.
    * They stay at the top of the list until those dates pass.
    * Rejected:
      * Storing them as unknown.
      * Capping `sort_date` at the first-seen day.
*   ~~**Q2: Refresh rule for skipped jobs.**~~ **Decided 2026-12-08 (author): refresh only when the listing changes.**
    * A stored description is fetched again only when the listing's title, location or URL differs from the stored row (`id_mismatch`). There's no refresh by age.
    * Accepted risk: an edit to the description alone is never picked up while the job stays listed.
    * Rejected: refreshing after 14 or 30 days.
*   ~~**Q3: How scrapes are controlled.**~~ **Decided 2026-12-08 (author): internal HTTP endpoints. Amended while reconciling with the brief: on two runner containers, not on the scheduler.**
    * Two runner containers each serve `POST /start`, `/cancel` and `/resume`, plus `GET /status`:
      * `fast-runner` handles fast-lane scrapes.
      * `slow-runner` handles slow-lane scrapes (Workday, browser sites, SmartRecruiters) and every manual scrape.
    * Each runner owns its own scrape processes, so cancel and PID checks work inside that container.
    * The endpoints are on the internal Docker network only, protected by a shared secret.
    * The scheduler (tick loop only) and the API's admin routes are both clients of the runners. The API keeps its immediate 200/409 replies, and returns 503 when the runner it needs is unreachable.
    * Rejected:
      * A command table: queued replies, and a UI "queued" state.
      * Cooperative cancel: manual browser scrapes would share the API container's memory limit.
      * Scrapes as children of the scheduler: a scrape's memory spike could kill the scheduler.
      * One runner with 1.4 GB or 1 GB.
*   ~~**Manual scrapes with two runners.**~~ **Decided 2026-12-08 (author): every manual scrape runs on `slow-runner`.**
    * It's one run, Chromium is available, and it's cancelled in one place.
    * Before starting, the API asks both runners for their status, so a manual scrape still runs alone, as today.
    * Rejected:
      * Splitting by lane: two runs per click.
      * Choosing the runner from the companies in the scrape: one more routing rule.
*   ~~**Q4: Browser lifecycle.**~~ **Decided 2026-12-08 (author): one browser per scrape process, with limits.**
    * All 61 companies that use Chromium are routed to the slow lane: 54 `generic_browser`, plus 7 `html_cards` with `render_list: true`. So at most one Chromium runs on the box.
    * A process-wide limit allows at most 2 open pages at once.
    * **The slow lane runs 2 companies at a time, down from 4** (`LANE_CONCURRENCY["slow"] = 2`). Adopted from the brief while reconciling.
      * Accepted cost: non-Workday slow-lane companies take longer, and some may not finish in the 00:00–09:00 window. Those carry over to the next night.
    * Accepted cost: a long run (the longest seen was 4.6 h) keeps one browser open throughout.
    * Rejected:
      * A browser per company: extra launches, more change.
      * A dedicated browser lane: browser companies run one after another, and outliers block the rest.
*   ~~**Q5: Admin authentication.**~~ **Decided 2026-12-08 (author): a bearer token checked inside FastAPI.**
    * A dependency on the admin routers (scrape control, export, jobs, analytics) checks `Authorization: Bearer <JOBHUNT_ADMIN_TOKEN>`.
    * `/feed` uses a separate `JOBHUNT_FEED_TOKEN`.
    * `/healthz` stays open.
    * The frontend gets a login page that stores the token, and sends it on every request.
    * Rejected:
      * Caddy basic auth: protection outside the app, and it can't be tested.
      * SSH tunnel only: no access without your SSH key.
*   ~~**Q6: Scrape window on the server.**~~ **Decided 2026-12-08 (author): 00:00–09:00 Asia/Kolkata, both lanes.**
    * Jobs are fresh by the Indian morning, and scraping doesn't overlap with daytime use of the future portal.
    * Rejected:
      * Indian daytime: overlaps portal use.
      * Fast lane all day: the lanes would follow different schedules.
*   ~~**Q7: Raw-file retention.**~~ **Decided 2026-12-08 (author): keep only the job-description PDF attachments.**
    * Measured on 2026-12-08, `data/jobs` holds 4.38 GB:

      | Content | Size | Decision |
      |---|---|---|
      | Attached job-description PDFs (8,262 files) | 1.77 GB | **Kept: the only copy** |
      | `raw_response.json` | 0.74 GB | No longer written |
      | `page.html` | 0.60 GB | No longer written |
      | `job.json` | 0.67 GB | No longer written: duplicates the database |
      | `description.*` | 0.60 GB | No longer written: duplicates the database |

    * Adapter bugs are reproduced with recorded fixtures (`crawl/recording.py`).
    * Correction to the brief: the folders are not all duplicates, because the PDFs exist nowhere else.
    * Rejected:
      * Raw data only for failed parses: needs a reliable "failed" rule, and a silently wrong parse would leave no raw data.
      * Raw data for every job for 14 days: more writes and a cleanup job.
*   ~~**Q8: Backups.**~~ **Decided 2026-12-08 (author): a nightly copy pulled to the laptop.**
    * The server runs `sqlite3 .backup` nightly, after the 09:00 IST scrape window closes. It keeps the last 2 copies locally (about 1.7 GB).
    * The laptop pulls the newest copy, the PDF folder and `config.yaml` with `rsync` over SSH whenever it's on. After a pull it writes a marker file on the server.
    * Accepted risk: no backup leaves the server while the laptop is off, and there's no history beyond the 2 server copies and whatever the laptop keeps.
    * Safeguard: `/healthz` reports how long ago the last pull happened, and an alert fires when it's more than 3 days.
    * Rejected:
      * restic to a Storage Box: another account and monthly cost.
      * Hetzner whole-disk backups: the SQLite file is copied live, and the copies stay with the same provider.

## Critical User Journeys (CUJs)

### CUJ 1: Open the Jobs page on the server

*   **Given**: the backend runs on Hetzner behind Caddy, and a scrape lane is running.
*   **When**: you open the Jobs page in a browser after login.
*   **Then**: the list, filter counts and "new since last visit" badge load. Each API call takes under 200 ms. The frontend is served as static files by Caddy.

### CUJ 2: A scheduled scrape skips known jobs

*   **Given**: an adapter with `skip_known_details` on, and a company with 300 listed jobs, of which 290 are already stored with descriptions.
*   **When**: the scheduler scrapes that company.
*   **Then**:
    * About 10 detail pages are requested: the new jobs, plus any due for refresh.
    * The 290 known jobs are recorded from their listing entries, stay active, and keep their stored descriptions.
    * The run's note shows how many jobs were skipped.

### CUJ 3: An ID collision is caught instead of hidden

*   **Given**: the skip is on for a company, and a new job arrives with an ID that already belongs to a stored job with a different title.
*   **When**: the scrape compares the listing with the stored row before skipping.
*   **Then**: the detail page is fetched anyway, the row gets the new description, and an `id_mismatch` is logged and shown on the scrape health page.

### CUJ 4: Chromium runs out of memory

*   **Given**: the browser lane is scraping a heavy site, and the API is serving requests.
*   **When**: the browser lane's container reaches its memory limit.
*   **Then**:
    * The kernel kills that scrape process, not the API.
    * The run is marked interrupted, and the recovery loop resumes it later.
    * The API keeps answering requests.

### CUJ 5: Deploy a change that includes a migration

*   **Given**: a new commit with an Alembic migration.
*   **When**: you deploy.
*   **Then**:
    * A database backup is taken first.
    * The migration runs as a separate manual step, not at container start.
    * The containers restart.
    * If the migration or the app fails, you restore the backup, or run `alembic downgrade`, and redeploy the previous commit.

### CUJ 6: Disk stays bounded for a month

*   **Given**: daily scrapes on the server for 30 days.
*   **When**: the nightly cleanup and log rotation run.
*   **Then**: `data/cache` stays under 1 GB, logs are kept for 14 days, total disk use stays under 20 GB, and an alert fires if the disk passes 80% full.

## Technical Plan (Architecture)

### Target layout on the server

```text
                          Internet
                             │  443 / 80 only
                   ┌─────────▼─────────┐
                   │  caddy  (64 MB)   │  HTTPS; serves frontend/dist; /api/* → api:8000
                   └─────────┬─────────┘
   internal Docker network "jobhunt"  (nothing below publishes a port)
                   ┌─────────▼─────────┐
                   │  api  (512 MB)    │─────────────┐  HTTP + X-Internal-Token
                   │  uvicorn ×2       │             │  start / cancel / resume / status
                   └───────────────────┘             │
                   ┌───────────────────┐             │
                   │ scheduler (256 MB)│─────────────┤  tick: plan each lane's chunk,
                   │ tick loop, sweep, │             │  ask its runner to start it;
                   │ recovery          │             │  recovery asks the owning runner
                   └───────────────────┘             │  to resume interrupted runs
                       ┌─────────────────────────────┴─────────────────────┐
             ┌─────────▼──────────┐                          ┌──────────▼─────────┐
             │ fast-runner        │                          │ slow-runner         │
             │ (512 MB, :8001)    │                          │ (1 GB, :8001,       │
             │ fast-lane scrapes, │                          │  shm 512 MB)        │
             │ HTTP only, no      │                          │ slow lane (2 at a   │
             │ Chromium           │                          │ time) + all manual  │
             └─────────┬──────────┘                          │ scrapes; Chromium   │
                       │ write                               └──────────┬─────────┘
                       ▼                                                │ write
              data/jobhunt.db (SQLite, WAL)  ◄──────────────────────────┘
              data/jobs/<co>/<id>/attachments/*.pdf · data/cache (≤1 GB, swept nightly)

   host cron: 09:30 IST sqlite3 .backup (keep 2) · alert.sh every 15 min · logrotate
   laptop:    rsync pull of backup + PDFs + config.yaml, then writes a marker file
```

There are five long-running containers: `caddy`, `api`, `scheduler`, `fast-runner` and `slow-runner`.
* **No Node container.** `vite build` runs at deploy time, and Caddy serves the output.
* **One backend image.** All backend containers share it, built from `backend/Dockerfile` with Chromium installed. Only `slow-runner` launches Chromium. A slimmer image without Chromium for the others is listed under Future Improvements.
* **Separate runner hostnames.** Each runner has a fixed `hostname` (`fast-runner`, `slow-runner`). `scrape_runs.host` therefore records which runner owns a run, and cancel and resume are sent there.

### Memory budget (4 GB RAM + 2 GB swap)

All figures are estimates; measure them with `docker stats` on the server (see the Verification Plan).

| Part | Limit | Expected use |
|---|---|---|
| OS, Docker, sshd, journald | — | ~350 MB |
| caddy | 64 MB | ~40 MB |
| api (2 uvicorn workers) | 512 MB | 200–300 MB |
| scheduler (tick loop, recovery, nightly sweep) | 256 MB | ~100–150 MB |
| fast-runner (control server + one fast-lane scrape child) | 512 MB | idle ~60 MB; running ~250–300 MB |
| slow-runner (control server + one slow-lane child, 2 companies at a time, + Chromium) | 1 GB | idle ~60 MB; running ~150 MB + Chromium 700–900 MB |
| Headroom for the page cache (SQLite reads) | — | ~1.2 GB |

**Who gets killed when memory runs out.**
* Each runner's scrape processes count against that runner's own limit.
* If Chromium pushes `slow-runner` past 1 GB, the kernel kills a process inside `slow-runner` only. The API, the scheduler and the fast lane carry on (goal 5, CUJ 4).
* The scheduler's recovery loop sees the interrupted run once its heartbeat is 180 s stale, and asks `slow-runner` to resume it.

**Accepted risk (author decision, 2026-12-08: the brief's ~1 GB scrape container, as two runners).**
* `slow-runner` at 1 GB is close to the estimated peak of one slow child plus Chromium (0.85–1.05 GB).
* Out-of-memory kills of browser companies are possible. Each one costs a resume, not data.
* If `docker stats` shows repeated kills in the first two weeks, raise `slow-runner` to 1.2 GB, which the page-cache headroom can absorb.
* All services use `restart: unless-stopped`.

### 1. Jobs page speed (implemented; one display addition)

**Already in commit `e050363` and migration `e3a9c4b7d2f1`, applied 2026-12-08:**
* `jobs.sort_date`: a VIRTUAL generated column, `COALESCE(posted_date, date(first_seen_at))`. SQLite computes it when read, so it takes no storage.
* Indexes:
  * `ix_jobs_active_sort (is_active, sort_date, id)`: the default "posted" sort reads one page from this index.
  * `ix_jobs_active_first_seen (is_active, first_seen_at)`: serves the "new since last visit" count.
  * `ix_jobs_facets (is_active, country, city, workplace_type, employment_type, source_platform, company_name)`: a covering index, so the dropdown counts never read the table.
* `api/query.py`: `apply_sort` orders by `sort_date` for "posted". `count()` uses `with_only_columns(func.count())` instead of counting a `SELECT jobs.*` subquery.
* `api/jobs.py`: the list defers `description_text`, `description_html` and `attachments`. `/jobs/facets` is cached in process, keyed by `MAX(updated_at)`. That's one index lookup, and the value changes exactly when a job is created, edited, closed or reopened.
* **Server caveat:** each uvicorn worker keeps its own facets cache, so 2 workers compute the counts twice after each change. That costs about 50 ms each, which is acceptable.

**New (Q1a):**
* `JobSummary` gains `sort_date`.
* The frontend date column shows `posted_date ?? sort_date`, with no label.
* `posted_date` stays NULL in the database. Feed and export don't change.

### 2. Detail-fetch skip with the ID gate

**Data the scrape needs.**
* Today `scrape.py` builds `known_ids` before each company: a set of job IDs that have a description.
* It becomes `known`: a map from `job_id` to the stored `(role_title, location_raw, source_url)` for jobs whose description is stored.
* `CompanyRef.known_ids` is replaced by `CompanyRef.known`.

**A shared decision helper in `adapters/base.py`.**
* An adapter calls it for each listing entry before requesting the detail page, passing the listing's job ID, title, location and URL:

  ```text
  detail_decision(company, job_id, title, location, url) -> FETCH | SKIP, reason
    FETCH "new"            job_id not in company.known
    FETCH "listing_dup"    job_id appears twice in this listing
    FETCH "id_mismatch"    stored title / location / URL differs from the listing (normalised:
                           lower-case, whitespace collapsed, URL without query string)
    SKIP  "known"          otherwise
  ```

* **Comparison rule:** a field the listing doesn't provide (None) isn't compared. If the listing provides none of the three, the helper always returns FETCH, because an unverifiable skip is never allowed.
* **Refresh (Q2):** there's no refresh by age. A stored description is fetched again only on `id_mismatch`.

**Turning it on.**
* `skip_known_details` is resolved in this order:
  1. The per-company setting in `adapters/custom_configs/<slug>.yaml`, if present.
  2. Otherwise, the list in `config.yaml` → `scrape.skip_known_details: [workday, greenhouse, ...]`.
  3. Otherwise off.
* `html_cards` and `generic_browser` may only be turned on per company.
* `generic_browser` **can't** be turned on until its ID rule changes, because its ID comes from the detail page (4,566 jobs). The design keeps it off. See Future Improvements.

**What a skipped job looks like in storage.**
* The adapter returns the listing entry with `listing_only=True`. `storage.py` already keeps the stored detail fields in that case (`storage.py:179`), marks the job seen and keeps it active.

**Visibility.**
* `company_runs` gains `skipped_known` and `id_mismatches` (integers).
* The scrape health page shows both per company and per run.
* Every `id_mismatch` is also written to `run_errors`, with the job ID and the field that differed, so a collision can be traced.

**The gate before any adapter is turned on.** All four must pass:

| Test | Where | Pass condition |
|---|---|---|
| 1. Listing ID = stored ID | `backend/tests/test_known_detail_skip.py`, one case per adapter, using recorded fixtures | For every fixture job, the ID passed to `detail_decision` equals the `job_id` that normalisation saves |
| 2. No duplicates within one run | Same file, plus the helper's runtime check | Fixture listings have unique IDs. At runtime, duplicates are always fetched (`listing_dup`) |
| 3. Stable across runs | Same file, two fixture recordings of the same board taken on different days | No job with an unchanged title, location and URL gets a different ID |
| 4. Database audit | `uv run python -m jobhunt.tools.audit_job_ids --adapter <tag>` | Exit code 0, or every hit explained in the rollout notes |

**Before/after measurement (goal 2).** Record a week of `company_runs.requests` per company before turning the flag on for an adapter.

### 3. Cache and per-job files

* **Nightly cache sweep.** It's a new scheduled job in the scheduler at 09:30 IST, after the window closes:
  1. Delete `data/cache` files older than the longest cache lifetime in use.
  2. If the folder is still over 1 GB, delete the oldest files until it's under.

  It only deletes files whose age is past their lifetime, so a scrape that's running never loses a page it's about to reuse.
* **Cache lifetimes.**
  * Listing pages: 1 hour (unchanged).
  * Detail pages: from 72 h to 24 h, once `skip_known_details` is on for at least the adapters with real requisition IDs. Before that, 72 h stays, because the cache is all that stops repeat fetches.
* **Per-job folders (Q7).**
  * `storage.py` stops writing `job.json`, `description.txt`, `description.html`, `raw_response.json` and `page.html`.
  * It still writes `attachments/` (the job-description PDFs).
  * `files_dir` stays set only for jobs with attachments.
  * `/jobs/{id}` lists only attachment files.
  * Adapter bugs are reproduced with `crawl/recording.py` fixtures.
* **Existing data on the server.**
  * Copy only `data/jobhunt.db` and `data/jobs/**/attachments/`.
  * Don't copy `data/cache`, `data/scrape` logs, or `jobhunt.db.bak-*` (about 3 GB).

### 4. Scheduler and two runners as separate processes (Q3, Q4, Q6, reconciliation)

**Runner process: `python -m jobhunt.control.runner --lane fast|slow`.** One runs in `fast-runner`, one in `slow-runner`.
* **Launches scrapes.** It holds `control/launcher.py` (moved from `api/launcher.py`) and starts scrape processes as its own children with `subprocess.Popen`, as today. So `_procs`, the PID check and the SIGTERM-based cancel all work inside the container. Its fixed `hostname` is what `scrape_runs.host` records.
* **Serves the internal control server.** It's built with Python's standard `http.server` (`ThreadingHTTPServer`), not FastAPI, so it adds about 1–5 MB rather than 30–50 MB.
  * It binds `0.0.0.0:8001` inside the container. The port isn't published in Compose.
  * Every request must carry `X-Internal-Token: <JOBHUNT_INTERNAL_TOKEN>`; otherwise it gets 401.

  | Endpoint | Calls | Reply |
  |---|---|---|
  | `POST /start` | `launcher.start(...)`. `fast-runner` accepts only `lane="fast"`. `slow-runner` accepts `lane="slow"` and manual scrapes (`lane=null`). | 202 `{pid, started}`, 409 `{detail}`, or 400 for the wrong lane |
  | `POST /cancel/{run_id}` | `launcher.cancel(...)` | 200 `{signalled}` |
  | `POST /resume/{run_id}` | `launcher.resume(...)` | 202, or 409 |
  | `GET /status` | `{lane, child_pid, child_started, busy: launcher.lane_busy(...)}` | 200 |

**Scheduler process: `python -m jobhunt.control.scheduler_service`.** It runs in `scheduler` and starts no scrape processes itself.
* **The one-minute tick.** It moves from `api/scheduler.py` to `control/scheduler.py`, and now plans each lane's chunk as before. For each lane that's idle inside the window (`00:00–09:00 Asia/Kolkata`, Q6), it sends `POST /start` to that lane's runner. Whether a lane is busy comes from the runner's `/status`, plus today's database check for an active manual run, which pauses both lanes.
* **Recovery.** `checkpoint.mark_orphans` marks runs whose heartbeat is more than 180 s stale. Liveness on another host is already judged by heartbeat (`checkpoint.is_alive`). Each run that can be resumed is sent as `POST /resume/{id}` to its owning runner. The runner is found from `run.host`, or from `lane_of(run)` when the host is unknown; manual runs go to `slow-runner`.
* **Nightly cache sweep.** It runs at 09:30 in the schedule time zone (part 3).
* **No control server.** Nothing calls the scheduler, so a scrape's memory use can't take it down.

**The API side.** `control/client.py` knows both runner URLs (`JOBHUNT_FAST_RUNNER_URL`, `JOBHUNT_SLOW_RUNNER_URL`) and uses `httpx` with a 10 s timeout.
* **`POST /scrape` (manual).**
  1. Call `/status` on both runners. If either is busy, or an active run exists in the database, return 409 as today.
  2. Otherwise send `POST /start` to `slow-runner`.
* **`/runs/{id}/cancel` and `/runs/{id}/resume`.** Sent to the runner named by `run.host`, or by `lane_of(run)` when the host is unknown.
* **`GET /scrape` and `GET /schedule`.** Combine both runners' `/status`. A runner that doesn't answer shows as `unreachable`.
* **Errors.** 409 replies pass through unchanged. If the runner a request needs is unreachable, the API returns **503** "runner unavailable".

**Laptop and test mode.**
* With `JOBHUNT_CONTROL_URL=embedded` (the default), `control/client.py` calls `control/launcher.py` and `control/scheduler.py` in-process. The FastAPI lifespan starts the tick there, as today.
* Production sets the two runner URLs, and the API never starts a tick.

**Browser (Q4, reconciliation).**
* `planner.py` routes every company that uses Chromium to the slow lane: adapter `generic_browser`, and `html_cards` with `render_list: true` (7 companies). So only `slow-runner` ever launches Chromium.
* `scheduler.LANE_CONCURRENCY["slow"]` drops from 4 to 2.
* `generic_browser.py` adds a process-wide `asyncio.Semaphore(2)` around page use, so at most 2 pages are open.
* One browser per scrape process, as today. `shutdown_browser()` closes it at exit.

### 5. Admin authentication (Q5)

* **`api/auth.py`.** It defines `require_admin`, a dependency that compares `Authorization: Bearer …` with `JOBHUNT_ADMIN_TOKEN` in constant time and raises 401 otherwise. It's applied to the `jobs`, `admin`, `analytics` and `scrape_health` routers.
* **`require_feed`.** The same check, using `JOBHUNT_FEED_TOKEN`, applied to the `feed` router.
* **Open endpoints.** `/healthz` and `/health` stay open, with counts only and no job data.
* **No token set means auth is off.** If `JOBHUNT_ADMIN_TOKEN` isn't set, the dependency lets everything through, so the laptop works as today. The production compose file sets it, and `/healthz` reports `"auth": false` when it isn't set, so a misconfigured server is visible.
* **Frontend.**
  * A `/login` page stores the token in `localStorage`. `lib/api.ts` sends it on every request, and on 401 clears it and redirects to `/login`.
  * Caddy serves the frontend and API from the same origin, so CORS isn't needed in production.
  * `cors_origins` stays for local development.

### 6. Configuration boundaries

* **`ScrapeSettings`.** `jobhunt/settings.py` gains `ScrapeSettings`, a dataclass with `countries`, `workday_detail_days`, `skip_known_details`, `detail_cache_hours` and `host_cooldown_minutes`. It's built once per scrape process from `config.yaml`, with environment variables taking precedence (`JOBHUNT_SCRAPE_COUNTRIES`, …).
* **`CompanyRef.settings`.** The runner (`scrape.py`) puts `ScrapeSettings` on each `CompanyRef`.
* **Adapters stop reading the config file.** The five adapters that call `load_user_config()` read `company.settings` instead: `phenom`, `eightfold`, `oracle_hcm`, `workday` and `successfactors`. Tests pass settings directly instead of patching file reads.
* **Crawl modules.** `crawl/polite.py` (detail cache hours) and `crawl/cooldowns.py` take their values as constructor or function arguments, passed down from `scrape.py`.
* **What still reads `config.yaml`.**
  * `api/query.py` reads the personal `filters:`, unchanged; that moves to the portal later.
  * `control/scheduler.py` reads `schedule:`.
  * `api/scrape_health.py` reads the time zone.

### 7. Operations

* **Container entry points.**
  * Use `exec`, so signals reach the process: `exec uv run uvicorn ...`.
  * Set `init: true`, so a tiny init process reaps zombie Chromium processes.
  * Remove `alembic upgrade` and `seed` from the image `CMD`.
* **Deploy (`deploy/deploy.sh`, run on the server):**
  1. `git pull`
  2. `npm ci && npm run build` (frontend)
  3. `docker compose build`
  4. `sqlite3 data/jobhunt.db ".backup data/backup/pre-deploy.db"`
  5. `docker compose run --rm api uv run alembic upgrade head`
  6. `docker compose up -d`

  **Rollback:** `git checkout <previous>`. Then either restore `pre-deploy.db`, or run `alembic downgrade -1` and redeploy.
* **Backups (Q8).**
  * Host cron at 09:30 IST runs `sqlite3 .backup` into `data/backup/jobhunt-YYYYMMDD.db` and keeps the 2 newest.
  * `deploy/pull_backup.sh` on the laptop rsyncs `data/backup/`, `data/jobs/**/attachments/` and `config.yaml`, then touches `data/backup/.last_pull` on the server.
* **Observability.**
  * Middleware in `main.py` logs method, path, status and duration for every request.
  * A SQLAlchemy `before/after_cursor_execute` hook logs any query over 200 ms.
  * `GET /healthz` returns:
    * whether the database is readable
    * free disk space and the percentage used
    * how long ago the scheduler last ticked (it touches `data/scheduler.tick` every minute)
    * each runner's `/status`, or `unreachable`
    * the age of the last backup pull
    * whether auth is on
* **Logs.** Logrotate is configured for `data/scrape/*.log`: daily, 14 copies, compressed.
* **Alerts.** A host cron checks `/healthz` every 15 minutes and alerts when:
  * disk use is over 80%
  * the scheduler hasn't ticked for more than 5 minutes
  * a runner is unreachable
  * the backup pull is more than 3 days old

  Where alerts go is open question Q9.

## Alternatives Considered

### Jobs page speed (implemented)

#### A1: Keep "unknown dates last" with an expression index
*   **Pros**: keeps the old order, where undated jobs come last, and needs no new column.
*   **Cons**:
    * The index would be `(is_active, posted_date IS NULL, posted_date DESC, id DESC)`. It serves only the descending sort; ascending would still sort every row.
    * The query's ORDER BY must match the index expression exactly, which is easy to break.
*   **Reason for Rejection**: Rejected by author. The never-empty `sort_date` serves both directions from one index, and you proposed it in `brainstorm_backlog.md` session 1.

#### A2: A STORED generated column instead of VIRTUAL
*   **Pros**: the value is written to disk, so reads don't compute it.
*   **Cons**: SQLite can't add a STORED generated column with `ALTER TABLE`. The 820 MB table would have to be rebuilt. The computation is one `COALESCE`, so storing it gains nothing.
*   **Reason for Rejection**: technical. Rebuilding the table costs far more than computing the value on read.

#### A3: A facets table rebuilt after each scrape
*   **Pros**: always cheap to read, and shared by every API worker.
*   **Cons**: one more table and one more writer, plus a hook in every scrape's finish path. It also goes out of date if a scrape crashes before the hook runs.
*   **Reason for Rejection**: technical. A cache keyed on `MAX(updated_at)` costs one index lookup and can't go out of date. The covering index makes recomputing it take about 50 ms.

#### A4: Approximate totals ("1,000+") for broad filters
*   **Pros**: no COUNT over large result sets.
*   **Cons**: the UI loses exact totals.
*   **Reason for Rejection**: no longer needed. After the change, the exact count is measured at 3–17 ms.

### Detail-fetch skip

#### B1: Extend Workday's `known_ids` skip as it is: ID only, no listing check
*   **Pros**: the smallest change. The skip already works this way for Workday.
*   **Cons**: a reused or colliding ID silently keeps the wrong description. The 2026-12-08 audit found 240 jobs with ID shapes at risk.
*   **Reason for Rejection**: Rejected by author ("This is very critical"). Every skip must check the stored title, location and URL, and the gate must pass first.

#### B2: Refresh skipped descriptions after 14 or 30 days (Q2)
*   **Pros**: picks up edits that don't change the listing.
*   **Cons**: about 7% (14 days) or 3–4% (30 days) of known jobs fetched again every day. It also needs a new `detail_fetched_at` column.
*   **Reason for Rejection**: Rejected by author. Fetch again only when the listing's title, location or URL changes.

#### B3: Turn the skip on for `generic_browser` by matching URLs
*   **Pros**: covers the 4,566 jobs whose ID only exists on the detail page.
*   **Cons**: needs a second lookup (`known_urls`), and its own stability test, since job URLs can carry session parameters.
*   **Reason for Rejection**: deferred to Future Improvements. The adapter stays off.

### Process layout

#### C1: Command table in SQLite (Q3)
*   **Pros**: no new network listener, a record of every command, and commands survive restarts.
*   **Cons**: start and cancel are queued (2–3 s), the UI needs a "queued" state, and commands pile up silently if the scheduler dies.
*   **Reason for Rejection**: Rejected by author in favour of the internal HTTP endpoint, which keeps immediate 200/409 replies.

#### C2: Cooperative cancel, with the API still starting manual scrapes (Q3)
*   **Pros**: the smallest code change.
*   **Cons**:
    * Manual browser scrapes share the API container's memory limit, which breaks goal 5.
    * The API image needs Chromium.
    * Two containers decide lane availability separately, so two scrapes can start at once.
*   **Reason for Rejection**: Rejected by author. It reserves 0.3–1 GB more memory and keeps the lane race.

#### C3: FastAPI/uvicorn for the runners' control servers
*   **Pros**: the same framework as the API, with request validation for free.
*   **Cons**: 30–50 MB more memory per runner, for four endpoints.
*   **Reason for Rejection**: technical. Python's standard `http.server` does the job for about 1–5 MB.

#### C4: One browser per company, or a dedicated browser lane (Q4)
*   **Pros**:
    * Per company: memory released between companies, and leaks contained.
    * Dedicated lane: exactly one browser and one company at a time.
*   **Cons**:
    * Per company: an extra launch per company, and more code.
    * Dedicated lane: about 4.8 hours a day of browser companies one after another, and a 4.6-hour outlier blocks the rest.
*   **Reason for Rejection**: Rejected by author in favour of one browser per scrape process, all browser companies on the slow lane, and at most 2 open pages.

#### C5: Several uvicorn workers before the scheduler is split out
*   **Pros**: more request capacity right away.
*   **Cons**: every worker would start its own scheduler, so scrapes would be duplicated.
*   **Reason for Rejection**: technical. The split comes first.

#### C6: A separate scraper server now
*   **Pros**: Chromium can't affect the API at all.
*   **Cons**: a second server's cost and upkeep, and SQLite can't be shared over a network, so it would need Postgres or an API between the two.
*   **Reason for Rejection**: deferred (from the brief). Reconsider only if out-of-memory kills keep happening after the limits in this design.

#### C8: Scrapes as children of the scheduler, in one 1.8 GB container
*   **Pros**: one fewer hop. The scheduler starts scrapes directly, and three containers instead of five.
*   **Cons**: a Chromium spike can get the scheduler killed along with its control server. Scheduling and the API's scrape control then stop until Docker restarts it.
*   **Reason for Rejection**: Rejected by author while reconciling with the brief, which puts scrapes in their own memory-limited container.

#### C9: One runner container for both lanes (1.4 GB or 1 GB)
*   **Pros**:
    * One control endpoint, and four containers instead of five.
    * At 1.4 GB, room for a fast child, a slow child and Chromium together.
*   **Cons**:
    * A browser spike can kill the fast lane's scrape as well.
    * At 1 GB, out-of-memory kills are frequent whenever a fast chunk overlaps a browser company.
*   **Reason for Rejection**: Rejected by author in favour of two runners: Chromium can only affect `slow-runner`.

#### C10: Splitting a manual scrape by lane, or choosing the runner from its companies
*   **Pros**:
    * Splitting by lane: manual scrapes get the same memory isolation as scheduled ones.
    * Choosing from the companies: fast-only manual scrapes stay on the fast runner.
*   **Cons**:
    * Splitting by lane: two runs per click, and cancel and the live view must merge them.
    * Choosing from the companies: one more routing rule to test.
*   **Reason for Rejection**: Rejected by author. Every manual scrape runs on `slow-runner`, and both runners are checked first, so it still runs alone.

#### C11: Slow-lane concurrency of 4, with only browser pages limited
*   **Pros**: more slow-lane work finished per night.
*   **Cons**: a higher peak in memory and processes on `slow-runner`.
*   **Reason for Rejection**: Rejected by author while reconciling with the brief (fix 7: "a slow-lane limit of 1–2"). The lane runs 2 at a time.

#### C7: Redis, a job queue, Kubernetes
*   **Pros**: standard tools for scaling out.
*   **Cons**: more parts to run than the work needs: one developer and a few requests per second.
*   **Reason for Rejection**: Rejected by author (from the brief).

### Hosting and data

#### D1: Move to Postgres now
*   **Pros**: concurrent writers, `pg_dump`, pgvector later.
*   **Cons**:
    * Breaks the FTS5 ranked search: search would fall back to unranked `ILIKE`.
    * Weakens the change feed's ordering.
    * Costs about 300–500 MB of RAM.
    * The `sort_date` expression would need rewriting (`date()` is SQLite-only).
*   **Reason for Rejection**: Rejected by author for now (from the brief). None of the triggers for switching has fired.

#### D2: Caddy basic auth, or SSH-tunnel-only admin (Q5)
*   **Pros**:
    * Basic auth: no application code.
    * SSH tunnel: nothing is reachable from the internet at all.
*   **Cons**:
    * Basic auth: protection lives outside the app, can't be tested, and one shared login.
    * SSH tunnel: no access without your SSH key.
*   **Reason for Rejection**: Rejected by author in favour of a bearer token checked inside FastAPI.

#### D3: Indian daytime, or a different window per lane (Q6)
*   **Pros**: same-day pickup of new postings.
*   **Cons**: overlaps with daytime use of the future portal.
*   **Reason for Rejection**: Rejected by author in favour of 00:00–09:00 Asia/Kolkata.

#### D4: Keep raw responses, for failed parses only or for every job for 14 days (Q7)
*   **Pros**: you can replay how a production page looked when a job was parsed wrongly.
*   **Cons**: 0.1–1.3 GB of disk, a cleanup job, and (for failed parses only) a reliable "failed" rule.
*   **Reason for Rejection**: Rejected by author. Only the PDFs are kept, and bugs are reproduced with recorded fixtures.

#### D5: restic to a Storage Box, or Hetzner whole-disk backups (Q8)
*   **Pros**: backups off the server, independent of the laptop. restic also keeps versioned history.
*   **Cons**:
    * restic: a new account and a monthly cost.
    * Hetzner backups: the SQLite file is copied while in use, and the copies stay with the same provider.
*   **Reason for Rejection**: Rejected by author in favour of pulls to the laptop. The risk is accepted, with an alert after 3 days without a pull.

#### D6: A grey "first seen" label, or a tooltip, for undated jobs (Q1a)
*   **Pros**: a stated posted date and an inferred one look different on screen, which keeps to the "never guess" rule.
*   **Cons**: the date column looks less uniform.
*   **Reason for Rejection**: Rejected by author. Show `sort_date` with no label, and accept that inferred dates look like real ones.

#### D7: Store future posted dates as unknown, or cap their sort (Q1b)
*   **Pros**: 17 future-dated jobs would stop sitting at the top of the list.
*   **Cons**: changes stored data, or needs a migration to recreate the generated column.
*   **Reason for Rejection**: Rejected by author. Leave them as they are.

#### D8: Two Docker images (a slim API image without Chromium)
*   **Pros**: about 1.5–2 GB less disk, and a smaller API image.
*   **Cons**: two builds and two Dockerfiles to maintain.
*   **Reason for Rejection**: deferred to Future Improvements. One image keeps deploys simple while there's room on the 40 GB disk.

--------------------------------------------------------------------------------

## Open Questions (added while drafting the Technical Plan)

*   ~~**Q9: Alert channel.**~~ **Decided 2026-12-08 (author): Telegram.**
    * A host cron script calls `/healthz` every 15 minutes and posts problems to a Telegram bot with `curl`.
    * `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` live in the server's `.env`.
    * Rejected:
      * Email: SMTP credentials on the server, and a risk of spam filtering.
      * A UI banner only: problems would go unseen until the dashboard is opened.

--------------------------------------------------------------------------------

## Non-Functional Requirements

*   **Security & privacy.**
    * Three secrets live in the server's `.env`, which is git-ignored and never committed:
      * `JOBHUNT_ADMIN_TOKEN`
      * `JOBHUNT_FEED_TOKEN`
      * `JOBHUNT_INTERNAL_TOKEN`
    * The Telegram bot token is also there.
    * Only Caddy publishes ports.
    * The runners' control servers listen only on the internal Docker network and reject requests without the internal token.
    * Stored files still have their scripts disabled: HTML/SVG/JS are served as `text/plain` (`api/jobs.py`).
*   **Performance.**
    * `/jobs`, `/jobs/facets` and the "new since" count stay under 200 ms on the server while a scrape runs.
    * The request-timing log is the evidence.
*   **Rollout & rollback.**
    * **One deployable phase at a time.** Each phase in the implementation plan is its own commit and can be deployed and checked before the next.
    * **Migrations.** One new migration, adding `company_runs.skipped_known` and `id_mismatches`. It has a working `downgrade()`.
    * **The skip.** It is off by default and turned on per adapter in `config.yaml`. Turning it off again is a config change with no deploy.

--------------------------------------------------------------------------------

### Additional Resources

*   [concepts_brief.md](../../concepts_brief.md): analysis, risks and the ranked fix list.
*   [brainstorm_backlog.md](../../brainstorm_backlog.md): follow-up sessions 1–4 are covered by this design.
*   `backend/jobhunt/tools/audit_job_ids.py`: the job-ID audit, results in the brief under fix 8a.
*   `docs/system-design.md`, `docs/database-design.md`, `docs/integration.md`.

### Future Improvements

*   **URL-based skip for `generic_browser`.** Look jobs up by `source_url` (`known_urls`), so the 4,566 jobs whose ID only exists on the detail page can skip safely. This needs its own stability test for URLs.
*   **Fix unsafe ID rules per company.** For example, Nitor Infotech's card-position IDs, and `html_cards` boards that hash title + location. Each fix needs the audit run before and after, and turns the skip on for that company.
*   **A slim API image.** A second Dockerfile without Playwright would save about 1.5–2 GB of disk.
*   **Off-site backups.** If the laptop turns out to be off too often, move to restic and a Storage Box.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

The work ships as seven phases, in this order. Each phase is one commit, passes the full test suite and ruff on its own, and can be deployed by itself. Phase 0 is already done.

**Phase 0: Jobs page speed. Done in `e050363` and applied.**
* `backend/alembic/versions/e3a9c4b7d2f1_jobs_sort_date.py`
* `backend/jobhunt/models.py` (`sort_date` and three indexes)
* `backend/jobhunt/api/query.py` (sort, count)
* `backend/jobhunt/api/jobs.py` (deferred columns, facets cache)
* `backend/tests/test_api.py` (`test_posted_sort_uses_first_seen_day_when_undated`)

No further work, except the display change in Phase 1.

### Phase 1: Undated-job display and observability

#### 1. `backend/jobhunt/schemas.py` (Modify)
*   **Type / Scope**: Pydantic schemas.
*   **Proposed Changes**: add `sort_date: date | None = None` to `JobSummary`. `JobDetail` inherits it.

#### 2. `frontend/src/lib/api.ts` (Modify)
*   **Type / Scope**: TypeScript API types.
*   **Proposed Changes**: add `sort_date: string | null` to the `JobSummary` type.

#### 3. `frontend/src/pages/Jobs.tsx` (Modify)
*   **Type / Scope**: React page.
*   **Proposed Changes**: line 164 becomes `Posted ${fmtDate(j.posted_date ?? j.sort_date)}`. The "Posting date not stated" text is removed, per Q1a. The existing "· first seen …" text on the same line stays, so you can still see the first-seen date next to it.

#### 4. `frontend/src/pages/JobDetail.tsx` (Modify)
*   **Type / Scope**: React page.
*   **Proposed Changes**: line 48 falls back to `job.sort_date` when `posted_date` is null and `posted_date_raw` is empty. A raw "as written" value still wins over the inferred date.

#### 5. `backend/jobhunt/main.py` (Modify)
*   **Type / Scope**: FastAPI app.
*   **Proposed Changes**:
    * HTTP middleware logs `method path status duration_ms` to logger `jobhunt.requests`.
    * A SQLAlchemy `before_cursor_execute` / `after_cursor_execute` listener on `db.engine` logs statements that take over `JOBHUNT_SLOW_QUERY_MS` (default 200) to `jobhunt.slowsql`, with the SQL trimmed to 300 characters.
    * New `GET /healthz` returning:
      * `{db: ok|error, disk_used_pct, scheduler_tick_age_s, runners: {fast, slow}, backup_pull_age_h, auth: bool}`
      * `scheduler_tick_age_s` comes from the mtime of `data/scheduler.tick`, which the tick touches every minute.
      * `runners` is `"embedded"` until Phase 5.
      * `backup_pull_age_h` is read from `data/backup/.last_pull` mtime, or null.
    * `/health` stays as it is.

#### 6. `backend/tests/test_health.py` (Modify)
*   **Type / Scope**: tests.
*   **Proposed Changes**: `/healthz` returns the keys above. With no `.last_pull` file, `backup_pull_age_h` is null. A slow-query test sets the threshold to 0 and checks that a log line is written.

#### 7. `backend/tests/test_api.py` (Modify)
*   **Type / Scope**: tests.
*   **Proposed Changes**: a list item carries `sort_date`. For an undated job, `sort_date` equals the first-seen day.

### Phase 2: Configuration boundaries

#### 8. `backend/jobhunt/settings.py` (Modify)
*   **Type / Scope**: settings.
*   **Proposed Changes**:
    * Add a frozen dataclass `ScrapeSettings`:
      * `countries: tuple[str, ...]`
      * `workday_detail_days: int | None`
      * `skip_known_details: frozenset[str]`
      * `detail_cache_hours: float`
      * `host_cooldown_minutes: float`
      * `respect_robots_txt: bool`
    * Add `scrape_settings() -> ScrapeSettings`, built from `config.yaml` `scrape:` and `crawl:`. Environment variables override:
      * `JOBHUNT_SCRAPE_COUNTRIES` (comma-separated)
      * `JOBHUNT_SKIP_KNOWN_DETAILS` (comma-separated adapter tags)
      * `JOBHUNT_DETAIL_CACHE_HOURS`
    * `respect_robots_txt()` reads from it.

#### 9. `backend/jobhunt/adapters/base.py` (Modify)
*   **Type / Scope**: adapter base types.
*   **Proposed Changes**: `CompanyRef` gains `settings: ScrapeSettings`, defaulting to one built from an empty config, so existing tests construct it unchanged. (The `known` map is added in Phase 3.)

#### 10. `backend/jobhunt/adapters/workday.py`, `eightfold.py`, `oracle_hcm.py`, `phenom.py`, `successfactors.py` (Modify)
*   **Type / Scope**: adapters.
*   **Proposed Changes**: replace each `load_user_config().get("scrape")…` read with `company.settings.countries`. Workday also reads `company.settings.workday_detail_days`. Remove the `load_user_config` imports.

#### 11. `backend/jobhunt/crawl/polite.py`, `backend/jobhunt/crawl/cooldowns.py` (Modify)
*   **Type / Scope**: crawler.
*   **Proposed Changes**:
    * `PoliteClient.__init__` takes `detail_cache_hours: float`, replacing the `load_user_config()` read at line 225.
    * `cooldowns` functions take `minutes: float`.
    * Defaults match today's values, so callers that don't pass them behave as before.

#### 12. `backend/jobhunt/scrape.py` (Modify)
*   **Type / Scope**: scrape runner.
*   **Proposed Changes**: build `scrape_settings()` once per process. Put it on every `CompanyRef`, and pass `detail_cache_hours` and `host_cooldown_minutes` to `PoliteClient` and cooldowns.

#### 13. `backend/tests/test_adapters.py`, `test_workday_fallbacks.py`, `test_crawl_schedule.py` (Modify)
*   **Type / Scope**: tests.
*   **Proposed Changes**: replace monkeypatched `load_user_config` with `CompanyRef(settings=ScrapeSettings(...))`. Add a test that no module under `jobhunt/adapters/` imports `load_user_config`, using a grep over source files.

### Phase 3: Detail-fetch skip with the ID gate

#### 14. `backend/alembic/versions/<new>_company_runs_skip_counters.py` (Create)
*   **Type / Scope**: migration.
*   **Proposed Changes**: add `company_runs.skipped_known INTEGER NULL` and `company_runs.id_mismatches INTEGER NULL`. `downgrade()` drops both.

#### 15. `backend/jobhunt/models.py` (Modify)
*   **Type / Scope**: ORM.
*   **Proposed Changes**: add the two `CompanyRun` columns.

#### 16. `backend/jobhunt/adapters/base.py` (Modify)
*   **Type / Scope**: adapter base.
*   **Proposed Changes**:
    * Replace `CompanyRef.known_ids: frozenset[str]` with `known: Mapping[str, KnownJob]`, where `KnownJob` is a frozen dataclass of `title, location, url`, all nullable.
    * Add `skip_enabled: bool` on `CompanyRef`, resolved by the runner.
    * Add `detail_decision(company, job_id, title, location, url, seen: set[str]) -> tuple[bool, str]`, returning fetch and a reason:
      * `"new"`, `"listing_dup"`, `"id_mismatch:<field>"`, `"unverifiable"` or `"known"`.
      * It normalises before comparing: case-fold, collapse whitespace, and drop the URL's query and fragment.
      * When `skip_enabled` is false, it always returns `(True, "disabled")`.
    * Add a `SkipStats` counter that adapters fill and the runner reads.

#### 17. `backend/jobhunt/scrape.py` (Modify)
*   **Type / Scope**: scrape runner.
*   **Proposed Changes**:
    * `_incremental_hints` (lines 100–115) selects `job_id, role_title, location_raw, source_url` for rows with a description and builds `known`.
    * `skip_enabled` is resolved in this order:
      1. per-company `skip_known_details` in the custom config, if set
      2. adapter tag in `ScrapeSettings.skip_known_details`
      3. otherwise false
    * `html_cards` and `generic_browser` are only turned on by the per-company setting. `generic_browser` is forced off.
    * After each company, `SkipStats` is written to `company_runs.skipped_known` / `id_mismatches`. Each mismatch becomes a `RunError` row with kind `id_mismatch` and the job ID and field in its message.

#### 18. `backend/jobhunt/adapters/workday.py` (Modify)
*   **Type / Scope**: adapter.
*   **Proposed Changes**: line 352 (`if jid in company.known_ids`) becomes a `detail_decision(...)` call, with listing title (`title`), location (`locationsText`) and URL (`externalPath`). The existing age window (`skipped_old`) runs after it, unchanged.

#### 19. `backend/jobhunt/adapters/{phenom,smartrecruiters,eightfold,oracle_hcm,successfactors,darwinbox,workable,zoho_recruit,peoplestrong,ripplehire,pyjamahr,custom_json,html_cards}.py` (Modify)
*   **Type / Scope**: adapters, 13 files.
*   **Proposed Changes**:
    * Before each detail request, call `detail_decision` with that board's listing ID, title, location and URL.
    * On skip, return the `RawJob` with `listing_only=True` and no detail.
    * Each adapter's listing field names are taken from its existing fixture under `backend/tests/fixtures/<adapter>/`.
    * A listing that gives none of title, location or URL returns `"unverifiable"` and always fetches.
    * `generic_browser.py` doesn't call it; it stays off.

#### 20. `backend/jobhunt/adapters/custom_configs/README_configs.md` (Modify)
*   **Type / Scope**: docs.
*   **Proposed Changes**: document the per-company `skip_known_details: true|false` key, and the rule that it's allowed only after `audit_job_ids --adapter` and the fixture tests pass.

#### 21. `config.yaml` (Modify)
*   **Type / Scope**: config.
*   **Proposed Changes**: add `scrape.skip_known_details: []`, empty at first. Adapters are added one at a time after their gate passes.

#### 22. `backend/jobhunt/api/scrape_health.py`, `backend/jobhunt/schemas.py`, `frontend/src/pages/ScrapeHealth.tsx` (Modify)
*   **Type / Scope**: API and UI.
*   **Proposed Changes**: expose `skipped_known` and `id_mismatches` per company and per run, and show them as two columns in the scrape health tables. Any company with `id_mismatches > 0` in its last run gets a red marker.

#### 23. `backend/tests/test_known_detail_skip.py` (Create)
*   **Type / Scope**: tests (the gate).
*   **Proposed Changes**:
    * Unit tests for `detail_decision`: new, known, listing_dup, a mismatch on each field, unverifiable, disabled, and URL query-string normalisation.
    * For each of the 14 adapters that call it:
      * **Gate test 1.** Run the adapter on its recorded fixture, and check that the ID passed to `detail_decision` equals the `job_id` from `normalize()` for every job.
      * **Gate test 3.** Where two recordings exist, check that no job keeps its title, location and URL but changes its ID.
    * Plus an end-to-end case: a known job whose listing title changed is fetched, stored with the new description, and counted in `id_mismatches`.

#### 24. `backend/tests/fixtures/<adapter>/` (Create recordings as needed)
*   **Type / Scope**: test fixtures.
*   **Proposed Changes**: a second recording, on a different day, for each adapter going into the first rollout. It's captured with `jobhunt.adapters.record_fixture` and used by gate test 3.

#### 25. `backend/tests/test_workday_fallbacks.py`, `test_storage.py` (Modify)
*   **Type / Scope**: tests.
*   **Proposed Changes**: replace `known_ids=` with `known={...}` and `skip_enabled=True`. Assert that a skipped job keeps its stored description (the `listing_only` path in `storage.py:179`).

### Phase 4: Cache sweep and per-job files

#### 26. `backend/jobhunt/storage.py` (Modify)
*   **Type / Scope**: storage.
*   **Proposed Changes**:
    * `_write_files` stops writing `job.json`, `description.txt`, `description.html`, `raw_response.json` and `page.html`.
    * Attachment downloads into `attachments/` stay.
    * `files_dir` is set only when a job has attachments.
    * `_touch_job_json` is removed, along with its callers.

#### 27. `backend/jobhunt/api/jobs.py` (Modify)
*   **Type / Scope**: API.
*   **Proposed Changes**: `get_job` lists files only under `attachments/`. `/jobs/{id}/files/{name}` serves only paths under `attachments/`, as text/plain for active content types as today.

#### 28. `backend/jobhunt/crawl/cache_sweep.py` (Create)
*   **Type / Scope**: maintenance module.
*   **Proposed Changes**:
    * `sweep(cache_dir, max_age_s, cap_bytes) -> SweepResult` deletes files whose mtime is older than `max_age_s`. Then, while the total is over `cap_bytes`, it deletes the oldest files.
    * It returns counts and bytes freed.
    * A command-line entry point `python -m jobhunt.crawl.cache_sweep` takes `--max-age-hours` (default: the longest cache lifetime in use) and `--cap-gb 1`.

#### 29. `backend/jobhunt/tools/prune_job_files.py` (Create)
*   **Type / Scope**: one-off tool.
*   **Proposed Changes**:
    * Deletes the no-longer-written files from existing `data/jobs` folders: `job.json`, `description.*`, `raw_response.json` and `page.html`. It keeps `attachments/`, and clears `files_dir` for jobs without attachments.
    * Defaults to `--dry-run`, which prints counts and bytes.
    * For your laptop. The server never receives these files.

#### 30. `backend/tests/test_cache_sweep.py` (Create), `backend/tests/test_storage.py` (Modify)
*   **Type / Scope**: tests.
*   **Proposed Changes**:
    * The sweep deletes only expired files, then the oldest until under the cap.
    * Storage writes no per-job files for a job without attachments, and still writes `attachments/` when present.

### Phase 5: Scheduler and two runners as separate processes

#### 31. `backend/jobhunt/control/__init__.py`, `control/launcher.py`, `control/scheduler.py` (Create, by moving)
*   **Type / Scope**: package.
*   **Proposed Changes**:
    * `git mv` `api/launcher.py` to `control/launcher.py`, and `api/scheduler.py` to `control/scheduler.py`. Imports are updated.
    * `scheduler.LANE_CONCURRENCY` becomes `{"fast": 8, "slow": 2}`.
    * `_tick()` no longer calls `launcher.start` directly. It calls a `starter` function passed to `scheduler.start(...)`: `launcher.start` in embedded mode, `client.start_lane` in production. Lane-busy checks call a `busy(lane)` function passed in the same way.
    * The recovery step does the same: it calls a passed-in `resumer(run)`.
    * `scheduler.start()` also registers the nightly cache-sweep job at 09:30 in the schedule time zone.
    * Each tick touches `data/scheduler.tick`, which `/healthz` reads to report whether the scheduler is alive.

#### 32. `backend/jobhunt/control/runner.py` (Create)
*   **Type / Scope**: process entry point (`python -m jobhunt.control.runner --lane fast|slow`).
*   **Proposed Changes**:
    * Serves a `ThreadingHTTPServer` on `JOBHUNT_CONTROL_PORT` (default 8001) with four routes:
      * `POST /start`: a JSON body matching `launcher.start` keyword arguments. It's refused with 400 when the body's `lane` doesn't belong to this runner. `fast-runner` takes `"fast"`; `slow-runner` takes `"slow"` and `null` (manual).
      * `POST /cancel/{id}`
      * `POST /resume/{id}`
      * `GET /status`: `{lane, child_pid, child_started, busy}`.
    * Each route checks `X-Internal-Token` with `hmac.compare_digest`; a mismatch gets 401.
    * Replies are JSON. `AlreadyRunning` becomes 409, and `NotResumable` becomes 400.
    * On SIGTERM it closes the server. Running scrape children keep going: they're in their own session, as today, and the recovery loop resumes them after a container restart.

#### 33. `backend/jobhunt/control/scheduler_service.py` (Create)
*   **Type / Scope**: process entry point (`python -m jobhunt.control.scheduler_service`).
*   **Proposed Changes**:
    * Calls `control.scheduler.start(queue=True, recovery=True, starter=client.start_lane, busy=client.lane_busy, resumer=client.resume_run)`, then blocks until SIGTERM.
    * It has no HTTP server.

#### 34. `backend/jobhunt/control/client.py` (Create)
*   **Type / Scope**: HTTP client used by the API and the scheduler.
*   **Proposed Changes**:
    * Functions:
      * `start_lane(lane, **kw)`, which sends the chunk to that lane's runner.
      * `start_manual(**kw)`: checks both runners' `/status` and the active run in the database, then sends to `slow-runner`.
      * `cancel(run)` and `resume_run(run)`, which pick the runner from `run.host` (`fast-runner` / `slow-runner`), or from `launcher.lane_of(run)`, with manual runs going to slow.
      * `lane_busy(lane)` and `status()`, which return both runners' status, with `"unreachable"` for one that doesn't answer.
    * `httpx` with a 10 s timeout and the internal token. It raises `AlreadyRunning` on 409, and `RunnerUnavailable` on a connection error, timeout or 5xx.
    * When `JOBHUNT_CONTROL_URL=embedded`, every function calls `control.launcher` in-process instead, so the laptop and the tests run one process, as today.

#### 35. `backend/jobhunt/api/admin.py` (Modify)
*   **Type / Scope**: API routes.
*   **Proposed Changes**:
    * `POST /scrape` uses `client.start_manual`. `/runs/{id}/resume` and `/runs/{id}/cancel` use `client.resume_run` and `client.cancel`. `GET /scrape` and `GET /schedule` use `client.status()`.
    * `RunnerUnavailable` becomes 503 "runner unavailable". 409 replies pass through.
    * `GET /scrape/live` keeps reading the run, the snapshot and the log from the shared `data/` volume. It takes `api_child_pid` from `client.status()`, or null.

#### 36. `backend/jobhunt/main.py` (Modify)
*   **Type / Scope**: FastAPI app.
*   **Proposed Changes**: the lifespan starts the embedded scheduler, with `starter=launcher.start`, only when `JOBHUNT_CONTROL_URL=embedded`. `/healthz` reports `runners: client.status()`, with `"unreachable"` per runner when one doesn't answer.

#### 37. `backend/jobhunt/settings.py` (Modify)
*   **Type / Scope**: settings.
*   **Proposed Changes**:
    * Add:
      * `control_url: str = "embedded"`
      * `fast_runner_url: str = "http://fast-runner:8001"`
      * `slow_runner_url: str = "http://slow-runner:8001"`
      * `control_port: int = 8001`
      * `internal_token: str | None`
    * Remove `scheduler_enabled`. In embedded mode, the queue follows the new `JOBHUNT_EMBEDDED_QUEUE` flag (default false, which keeps today's laptop default), and recovery follows `auto_resume`.

#### 38. `backend/jobhunt/planner.py` (Modify)
*   **Type / Scope**: planner.
*   **Proposed Changes**: `SLOW_ADAPTERS` stays. The lane rule also returns `"slow"` for an `html_cards` company whose custom config has `render_list: true`, so `fast-runner` never launches Chromium.

#### 39. `backend/jobhunt/adapters/generic_browser.py` (Modify)
*   **Type / Scope**: adapter.
*   **Proposed Changes**: add a module-level `asyncio.Semaphore(2)`, acquired around every `new_context(...)` … `ctx.close()` block (lines 129–143 and 157–248), so at most 2 pages are open per process.

#### 40. `config.yaml` (Modify)
*   **Type / Scope**: config.
*   **Proposed Changes**: `schedule.timezone: "Asia/Kolkata"`, `window_start: "00:00"`, `window_end: "09:00"`.

#### 40a. `backend/tests/test_control.py` (Create); `test_api.py`, `test_checkpoint.py`, `test_planner.py` (Modify)
*   **Type / Scope**: tests.
*   **Proposed Changes**:
    * `test_control.py` starts two `runner` servers (lanes fast and slow) on ephemeral ports in threads, with a test token and a stubbed `launcher.start`. It checks:
      * 401 without the token
      * `fast-runner` refuses a manual or slow start with 400
      * start → 202, then a second start on the same runner → 409
      * `client.start_manual` returns 409 while the fast runner is busy
      * cancel and resume are sent to the runner named in `run.host`
      * `RunnerUnavailable` → 503 when a URL points at a closed port
      * embedded mode calls the launcher in-process
    * The scheduler tick, given stub `starter` and `busy` functions, starts each idle lane once.
    * Existing tests change imports to `jobhunt.control.launcher` / `jobhunt.control.scheduler`.
    * Planner test: an `html_cards` company with `render_list` goes to the slow lane. Slow-lane concurrency is 2.
    * Generic-browser test: a third concurrent page waits for the semaphore.

### Phase 6: Admin authentication

#### 41. `backend/jobhunt/api/auth.py` (Create)
*   **Type / Scope**: FastAPI dependencies.
*   **Proposed Changes**:
    * `require_admin` and `require_feed` read the `Authorization: Bearer` header and compare it with `settings.admin_token` / `settings.feed_token` using `hmac.compare_digest`. A mismatch raises 401 with `WWW-Authenticate: Bearer`.
    * If the matching setting is unset, the request passes, which is local-development mode.

#### 42. `backend/jobhunt/main.py`, `backend/jobhunt/settings.py` (Modify)
*   **Type / Scope**: app and settings.
*   **Proposed Changes**:
    * Settings gain `admin_token` and `feed_token` (`JOBHUNT_ADMIN_TOKEN`, `JOBHUNT_FEED_TOKEN`).
    * `include_router(..., dependencies=[Depends(require_admin)])` for `jobs`, `admin`, `analytics` and `scrape_health`, and `require_feed` for `feed`.
    * `/healthz` reports `auth: settings.admin_token is not None`.

#### 43. `frontend/src/lib/api.ts` (Modify)
*   **Type / Scope**: API client.
*   **Proposed Changes**: read the token from `localStorage['jobhunt.token']` and add `Authorization: Bearer …`. On 401, remove the token and `window.location.assign('/login')`. All reads and writes are wrapped in try/catch.

#### 44. `frontend/src/pages/Login.tsx` (Create), `frontend/src/App.tsx` (Modify)
*   **Type / Scope**: React page and routes.
*   **Proposed Changes**:
    * One token field. On submit, it stores the token and calls `/health` to check it, then redirects to `/`.
    * `App.tsx` adds the `/login` route and a "Log out" link that clears the token.

#### 45. `backend/tests/test_auth.py` (Create)
*   **Type / Scope**: tests.
*   **Proposed Changes**:
    * With a token set:
      * no header → 401
      * wrong token → 401
      * right token → 200
      * the feed token can't open admin routes, and the reverse
      * `/healthz` is open
    * With no token set, everything is open and `/healthz` shows `auth: false`.

### Phase 7: Server deployment

#### 46. `backend/Dockerfile` (Modify)
*   **Type / Scope**: image.
*   **Proposed Changes**: `CMD ["uv", "run", "uvicorn", "jobhunt.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]`, run in exec form. Migrations and the seed are removed from start-up. Add `procps`, so `ps` is available for `checkpoint._pid_alive`.

#### 47. `docker-compose.yml` (Modify) and `docker-compose.prod.yml` (Create)
*   **Type / Scope**: Compose.
*   **Proposed Changes**:
    * Base file, for local use: as today, minus the `frontend` service's production role.
    * Production override. All services use one backend image except `caddy`, all have `init: true` and `restart: unless-stopped`, and all mount `./data`:
      * `caddy` (`caddy:2`): publishes `80:80` and `443:443`, mounts `deploy/Caddyfile` and `frontend/dist`, `mem_limit: 64m`.
      * `api`: no `ports`, `mem_limit: 512m`, `JOBHUNT_CONTROL_URL=remote`, the runner URLs, and the tokens from `.env`.
      * `scheduler`: `command: uv run python -m jobhunt.control.scheduler_service`, `mem_limit: 256m`.
      * `fast-runner`: `command: uv run python -m jobhunt.control.runner --lane fast`, `hostname: fast-runner`, `mem_limit: 512m`, `cpu_shares: 512`.
      * `slow-runner`: `command: uv run python -m jobhunt.control.runner --lane slow`, `hostname: slow-runner`, `mem_limit: 1g`, `shm_size: 512m`, `cpu_shares: 512`.
    * All five are on network `jobhunt`. Only `caddy` publishes ports.

#### 48. `deploy/Caddyfile` (Create)
*   **Type / Scope**: Caddy config.
*   **Proposed Changes**:
    * The site block for the server's domain (from `{$JOBHUNT_DOMAIN}`) does three things:
      * `handle_path /api/* { reverse_proxy api:8000 }`, which strips `/api` as the Vite proxy does today.
      * `handle { root * /srv/frontend; try_files {path} /index.html; file_server }`.
      * Compression for `encode zstd gzip`.

#### 49. `deploy/deploy.sh` (Create)
*   **Type / Scope**: shell script, run on the server.
*   **Proposed Changes**: `set -euo pipefail`, then:
    1. `git pull`
    2. `(cd frontend && npm ci && npm run build)`
    3. `docker compose -f docker-compose.yml -f docker-compose.prod.yml build`
    4. `sqlite3 data/jobhunt.db ".backup data/backup/pre-deploy.db"`
    5. `docker compose … run --rm api uv run alembic upgrade head`
    6. `docker compose … up -d`

    The rollback steps are printed as a comment at the end.

#### 50. `deploy/backup.sh` (Create), `deploy/pull_backup.sh` (Create)
*   **Type / Scope**: shell scripts.
*   **Proposed Changes**:
    * `backup.sh` runs on the server from host cron, daily at 09:30 IST. It runs `sqlite3 data/jobhunt.db ".backup data/backup/jobhunt-$(date +%Y%m%d).db"` and keeps the 2 newest.
    * `pull_backup.sh` runs on the laptop. It rsyncs `data/backup/`, `data/jobs/` (only `**/attachments/**`) and `config.yaml` over SSH, then runs `ssh … touch data/backup/.last_pull`.

#### 51. `deploy/alert.sh` (Create)
*   **Type / Scope**: shell script, run by host cron every 15 minutes.
*   **Proposed Changes**:
    * `curl -fsS http://localhost/api/healthz` through Caddy.
    * It alerts when:
      * the call fails
      * `disk_used_pct > 80`
      * `scheduler_tick_age_s > 300`
      * either runner is `"unreachable"`
      * `backup_pull_age_h > 72`
    * To alert, it posts to `https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/sendMessage` with `chat_id=$TELEGRAM_CHAT_ID`.
    * A state file stops the same alert repeating more than once every 6 hours.

#### 52. `deploy/crontab`, `deploy/logrotate.conf` (Create)
*   **Type / Scope**: host config.
*   **Proposed Changes**:
    * The crontab lists `backup.sh` (09:30 IST), `alert.sh` (every 15 minutes) and logrotate.
    * `logrotate.conf` rotates `data/scrape/*.log` daily, keeps 14 copies, compressed, with `copytruncate`.

#### 53. `.env.example` (Create)
*   **Type / Scope**: config template.
*   **Proposed Changes**: lists `JOBHUNT_ADMIN_TOKEN`, `JOBHUNT_FEED_TOKEN`, `JOBHUNT_INTERNAL_TOKEN`, `JOBHUNT_DOMAIN`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` with empty values. `.env` stays git-ignored.

#### 54. `Makefile` (Modify)
*   **Type / Scope**: developer commands.
*   **Proposed Changes**: add `scheduler` (runs `python -m jobhunt.control.scheduler_service`), `runner LANE=fast|slow` (runs `python -m jobhunt.control.runner --lane $(LANE)`), `deploy` (runs `deploy/deploy.sh`), `cache-sweep` and `prune-job-files` (with dry run).

### Documentation (updated in the phase that changes the code)

#### 55. `README.md`, `docs/system-design.md`, `docs/database-design.md`, `docs/integration.md` (Modify)
*   **Proposed Changes**:
    * The process layout: five containers (caddy, api, scheduler, fast-runner, slow-runner), and the runners' control servers.
    * The `sort_date` column and the new indexes.
    * The `company_runs` skip counters.
    * Feed auth (`JOBHUNT_FEED_TOKEN`).
    * Data rules: undated jobs display `sort_date` (Q1a), noted as a display-only exception to "never guess".
    * Corrected counts: 738 companies, about 62k jobs, real disk figures.

#### 56. `docs/code/backend/jobhunt/**` (Modify/Create, one page per source file)
*   **Proposed Changes**:
    * Mirror every code change above:
      * `api/jobs.md`, `api/query.md`, `api/admin.md`
      * `models.md`, `schemas.md`, `settings.md`, `scrape.md`, `storage.md`, `planner.md`, `main.md`
      * `adapters/base.md` and the 15 adapter pages
      * `crawl/polite.md`, `crawl/cooldowns.md`
    * Move `api/launcher.md` and `api/scheduler.md` to `control/`.
    * Create `control/runner.md`, `control/scheduler_service.md`, `control/client.md`, `api/auth.md`, `crawl/cache_sweep.md`, `tools/prune_job_files.md` and `tools/audit_job_ids.md`.

#### 57. `docs/code/frontend/src/**` (Modify/Create)
*   **Proposed Changes**: update `lib/api.md`, `App.md`, `pages/Jobs.md`, `pages/JobDetail.md` and `pages/ScrapeHealth.md`. Create `pages/Login.md`.

### Verification Plan

*   **Build**: `cd frontend && npm run build`; `docker compose -f docker-compose.yml -f docker-compose.prod.yml build`.
*   **Unit tests**: `cd backend && uv run pytest -q`. Every phase keeps the full suite passing; there are 190 tests at Phase 0.
*   **Static analysis**: `uv run ruff check .` and `uv run ruff format --check .` in `backend/`; `npm run lint` in `frontend/`.
*   **Gate for the skip (per adapter)**: `test_known_detail_skip.py` passes, and `uv run python -m jobhunt.tools.audit_job_ids --adapter <tag>` exits 0 or its hits are explained, before the tag is added to `scrape.skip_known_details`.
*   **Migration round trip**: on a copy of `data/jobhunt.db`, run `alembic upgrade head`, then `downgrade -1`, then `upgrade head`, plus `PRAGMA integrity_check`.
*   **On the server (once, after Phase 7)**:
    1. `nmap` from outside shows only 80/443.
    2. `/api/jobs` without a token returns 401.
    3. `/api/healthz` shows `auth: true` and the scheduler reachable.
    4. With a browser chunk running, `docker stats` shows `slow-runner` under 1 GB and `fast-runner` under 512 MB, and the request-timing log shows `/jobs` under 200 ms. Repeated out-of-memory kills of `slow-runner` in the first two weeks mean raising its limit to 1.2 GB.
    5. A manual scrape started from the UI runs exactly once, with two API workers.
    6. Cancel stops it within seconds.
    7. Stopping `slow-runner` makes the API return 503 for manual scrapes, and Telegram gets an alert within 15 minutes. Stopping `scheduler` makes `scheduler_tick_age_s` grow, and the alert fires after 5 minutes.
*   **Measurements to keep**:
    * `company_runs.requests` per company for one week before and after each adapter is added to the skip list (goal 2).
    * `du -sh data/cache data/jobs` weekly for the first month (goal 4).

--------------------------------------------------------------------------------

*Drafted with EGM*
