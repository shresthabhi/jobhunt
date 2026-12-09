# jobhunt Scraper Backend: Ready for a 4 GB Hetzner Server

*   **Author:** abhinav_github
*   **Status:** Proposed. EGM review concluded 2026-12-09; the round-2 findings in [stage9-implementation-readiness-round2.md](reviews/scraper-hetzner-readiness/stage9-implementation-readiness-round2.md) were fixed in the plan the same day (not re-reviewed: the re-audit cap was reached).
*   **Date:** 2026-12-08
*   **Predecessor:** [concepts_brief.md](../brainstorms/2026-12-07-hosting-and-matching/concepts_brief.md), [brainstorm_backlog.md](../brainstorms/2026-12-07-hosting-and-matching/brainstorm_backlog.md) (sessions 1–4)

--------------------------------------------------------------------------------

## Overview

jobhunt scrapes job postings from 738 company career sites into a SQLite database (62,453 jobs on 2026-12-08) and serves them through a FastAPI backend and a React frontend. Today it runs only on a laptop. This design moves the **scraper backend** onto one Hetzner server (4 GB RAM, 40 GB disk) without running out of memory or disk, and without exposing unauthenticated endpoints. The laptop's Docker setup runs the same layout as the server.

It covers these pieces of work (as revised after the review, 2026-12-09):

1. **Jobs page speed.** *Already implemented and applied:* commit `e050363`, migration `e3a9c4b7d2f1`. This design records it as the baseline.
2. ~~**Detail-fetch skip.**~~ Moved to its own design, [detail-fetch-skip.md](detail-fetch-skip.md).
3. **Cache and raw-file policy.** Keep `data/cache` and `data/jobs` within a fixed disk budget.
4. **Server layout.** A scheduler that only keeps the schedule, two runner containers that do the scraping (a fast lane, and a slow lane that holds Chromium), and an API, all coordinated through the database. Each container has a memory limit, and only Caddy listens publicly.
5. ~~**Configuration boundaries.**~~ Postponed; each environment mounts its own `config.yaml`.
6. **Admin login** with a session cookie.
7. **Deployment:** separate laptop and server Compose files with the same layout, backups pulled to the laptop, and plain HTTP until a domain is bought.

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

**2–3. Repeated detail downloads, and why the skip isn't safe yet: moved to [detail-fetch-skip.md](detail-fetch-skip.md)** (author decision D1 B, 2026-12-09).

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
2–3. ~~**Fewer detail requests; no silent wrong descriptions.**~~ **Moved to [detail-fetch-skip.md](detail-fetch-skip.md).**
4. **Disk stays within budget.**
   * On the server, `data/cache` stays under 1 GB, per-job raw folders are off, and total disk use stays under 20 GB.
   * *Check:* `/healthz` reports `disk_used_pct`; it is read by hand until push alerts are added (deferred 2026-12-09).
5. **Memory stays within budget.** Every container has a memory limit; the total is about 3 GB, with 2 GB of swap as a margin. If memory runs out, the kernel kills a scrape process, not the API. *Check:* `docker stats` while the browser lane runs, and no API restarts caused by running out of memory over two weeks.
6. **Nothing unauthenticated is public.**
   * Only Caddy listens on a public port: port 80 for now, plus 443 once a domain is bought (see "No domain yet" in §7). The API, scheduler and runners publish no ports.
   * Every router needs a logged-in session cookie, except `/health`, `/healthz` and `/auth/login`. `/feed` needs `JOBHUNT_FEED_TOKEN` instead.
   * *Check:* scan the server from outside with `nmap` (only 80, later 80/443); a request without the cookie gets 401.
7. **The API can scale to more workers later.** It runs **one** uvicorn worker for now (D5). Because the scheduler and runners live in their own containers, raising it to two later (`--workers 2`, when the candidate portal brings real users) is a one-line change that can't start a second scheduler. *Check:* a scrape launched from the UI runs exactly once, and the API container has no scheduler or runner threads (`JOBHUNT_EMBEDDED_WORKERS=false`).
8. ~~**Adapters get settings as arguments.**~~ **Postponed (author, 2026-12-09).** Phase 2 is moved to Future Improvements. Each environment gets its own `config.yaml`, mounted read-only into every backend container.
9. **Problems are visible without SSH.**
   * Requests are timed, and slow queries are logged.
   * `/healthz` reports database access, disk use, how long ago the scheduler last ticked, each runner's state, and the age of the last backup pull.
   * Push alerts (Telegram) are deferred (author, 2026-12-09); `/healthz` is checked by hand for now.
   * *Check:* stop the scheduler and see `scheduler_tick_age_s` grow on `/healthz`.
10. **The laptop runs the same layout as the server.** Docker Compose on the laptop starts the same separate containers as production (Caddy, API, scheduler, fast runner, slow runner), so problems with the split show up locally first. *Check:* `docker compose up` on the laptop shows the five services, and a scrape started from the UI runs in a runner container, not in the API.

## Non-Goals

*   **The candidate matching portal.** No users, resumes, extraction, scoring, login for candidates, or feed contract changes.
*   **Moving to Postgres.** SQLite stays. The brief's triggers for switching haven't fired.
*   **More than one server.** A second machine is considered only if Chromium out-of-memory kills keep happening after the limits in this design.
*   **Redis, message queues, Kubernetes or a separate job runner.**
*   **New adapters or broader coverage.** Coverage stays India-only (`scrape.countries`).
*   **The detail-fetch skip.** Moved to its own design, [detail-fetch-skip.md](detail-fetch-skip.md). Workday keeps today's ID-only skip unchanged.
*   **Redesigning the frontend.** The only frontend changes are the production build, the `posted_date ?? sort_date` date column (Q1a), a login page, and the "Starting…" / Cancel controls for scrapes.
*   **A domain name and HTTPS, for now.** The server is reached by its IP address over plain HTTP until a domain is bought; the Caddy config is written so adding the domain turns on HTTPS with no other change.
*   **Push alerts.** Telegram alerts are deferred; `/healthz` is checked by hand.
*   **Passing settings to adapters as arguments (old Phase 2).** Postponed; see Future Improvements.

## Open Questions

### Decisions after the review (author, 2026-12-09)

These follow the five-stage review ([stage9-implementation-readiness-round1.md](reviews/scraper-hetzner-readiness/stage9-implementation-readiness-round1.md) and [resolution-report.md](reviews/scraper-hetzner-readiness/resolution-report.md)) and override earlier entries below where they conflict.

| Topic | Decision |
|---|---|
| Scheduler vs runners | The scheduler **only keeps the schedule**: it decides what runs next and never launches scrapes. Scraping happens only in separate runner containers. (Confirms the layout in §4; rejects the review's idea of running the tick inside each runner.) |
| A separate database for runner coordination | Rejected by author: it would add lag between the scheduler, API and runners. Coordination stays in the one SQLite database. |
| How scrapes are started and cancelled (D2) | **Database polling (author, 2026-12-09).** The scheduler and the API write a request row; each runner checks for work every 1 s and starts it; a cancel is a status change that the scrape checks every 2 s. No internal HTTP servers, no internal token. Measured: 15 µs per runner poll, 2 µs per cancel check. See §4. |
| Compose files (Stage 9 R2) | Two **standalone** files: `docker-compose.yml` for the laptop and `docker-compose.prod.yml` for the server. Both run the **same layout** (Caddy, API, scheduler, fast runner, slow runner); only limits, ports and restart policy differ. |
| Domain and HTTPS | No domain yet. Caddy serves plain HTTP on port 80 by IP for now; HTTPS is switched on later by setting `JOBHUNT_DOMAIN`. |
| Push alerts (Stage 9 R4) | **Deferred.** `alert.sh` and Telegram are removed from this design; `/healthz` stays. |
| Admin login (D4, Stage 9 R5) | **Login with a session cookie, the way most websites do.** You enter the admin token once on `/login`; the server sets a secure cookie that the browser sends with every request, links and downloads included. Replaces the bearer token in `localStorage`. |
| Configuration boundaries (D3, Stage 9 R6) | **Postponed.** Phase 2 moves to Future Improvements; each environment mounts its own `config.yaml` read-only. |
| Detail-fetch skip location (D1) | **Own design (author, 2026-12-09):** [detail-fetch-skip.md](detail-fetch-skip.md), including the raw-list-values fix for blocker 1. Workday keeps today's ID-only skip until then. |
| API workers (D5) | **One worker (author, 2026-12-09).** One user, `/jobs` at ~17 ms, and it leaves memory for Chromium and the page cache. Move to two when the candidate portal brings real users, or if the UI stalls during large CSV exports. `make dev` always stays at one. |

### Decisions made while drafting (2026-12-08)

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
*   ~~**Q2: Refresh rule for skipped jobs.**~~ Moved with the skip to [detail-fetch-skip.md](detail-fetch-skip.md).
*   ~~**Q3: How scrapes are controlled.**~~ **Decided 2026-12-08 (author): internal HTTP endpoints on two runner containers. Superseded 2026-12-09 (author): database polling.**
    * Two runner containers, `fast-runner` (fast lane) and `slow-runner` (slow lane: Workday, browser sites, SmartRecruiters; plus every manual scrape), each own their scrape processes.
    * Nobody talks to a runner directly. The scheduler and the API write a row in a new `scrape_requests` table; each runner checks that table every second and starts the work for its lane. Details in §4.
    * Rejected:
      * Internal HTTP endpoints (the first version): two extra servers, a shared secret, routing code and a "runner unreachable" error path, to save under a second.
      * Cooperative cancel with the API starting manual scrapes: manual browser scrapes would share the API container's memory limit.
      * Scrapes as children of the scheduler: a scrape's memory spike could kill the scheduler.
      * One runner with 1.4 GB or 1 GB.
      * A separate database for coordination: adds lag and a second file to back up.
*   ~~**Manual scrapes with two runners.**~~ **Decided 2026-12-08 (author): every manual scrape runs on `slow-runner`.**
    * It's one run, Chromium is available, and it's cancelled in one place.
    * A manual scrape still runs alone, as today: the API only writes its request when no run is active or waiting in either lane, and it checks and writes in one locked database transaction, so a scheduled chunk can't slip in between.
    * Rejected:
      * Splitting by lane: two runs per click.
      * Choosing the runner from the companies in the scrape: one more routing rule.
*   ~~**Q4: Browser lifecycle.**~~ **Decided 2026-12-08 (author): one browser per scrape process, with limits.**
    * All 63 companies that use Chromium are routed to the slow lane: 54 `generic_browser`, plus 9 `html_cards` (5 with `render_list: true`, 4 with `paging.next_click`; counted 2026-12-09). So Chromium only ever runs in `slow-runner`.
    * A process-wide limit allows at most 2 open pages at once.
    * **The slow lane runs 2 companies at a time, down from 4** (`LANE_CONCURRENCY["slow"] = 2`). Adopted from the brief while reconciling.
      * Accepted cost: non-Workday slow-lane companies take longer, and some may not finish in the 00:00–09:00 window. Those carry over to the next night.
    * Accepted cost: a long run (the longest seen was 4.6 h) keeps one browser open throughout.
    * Rejected:
      * A browser per company: extra launches, more change.
      * A dedicated browser lane: browser companies run one after another, and outliers block the rest.
*   ~~**Q5: Admin authentication.**~~ **Decided 2026-12-08 (author): a bearer token checked inside FastAPI. Superseded 2026-12-09 by the session-cookie login above.**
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
    * Safeguard: `/healthz` reports how long ago the last pull happened (`backup_pull_age_h`); check it by hand until push alerts are added.
    * Rejected:
      * restic to a Storage Box: another account and monthly cost.
      * Hetzner whole-disk backups: the SQLite file is copied live, and the copies stay with the same provider.

## Critical User Journeys (CUJs)

### CUJ 1: Open the Jobs page on the server

*   **Given**: the backend runs on Hetzner behind Caddy, and a scrape lane is running.
*   **When**: you open the Jobs page in a browser after login.
*   **Then**: the list, filter counts and "new since last visit" badge load. Each API call takes under 200 ms. The frontend is served as static files by Caddy.

### CUJ 2–3: (moved)

The journeys for skipping known jobs and catching ID collisions moved to [detail-fetch-skip.md](detail-fetch-skip.md).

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
*   **Then**: `data/cache` stays under 1 GB, logs are kept for 14 days, total disk use stays under 20 GB, and `/healthz` shows `disk_used_pct` (checked by hand; push alerts are deferred).

## Technical Plan (Architecture)

### Target layout on the server

```text
                          Internet
                             │  port 80 now (443 once a domain exists)
                   ┌─────────▼─────────┐
                   │  caddy  (64 MB)   │  serves frontend/dist; /api/* → api:8000
                   └─────────┬─────────┘
   internal Docker network "jobhunt"  (nothing below publishes a port)
                   ┌─────────▼─────────┐
                   │  api  (512 MB)    │  manual start  → INSERT scrape_requests (lane=manual)
                   │  uvicorn          │  cancel        → UPDATE scrape_runs SET status=cancelled
                   └─────────┬─────────┘
                   ┌─────────┴─────────┐
                   │ scheduler (256 MB)│  every minute: plan each idle lane's chunk
                   │ schedule only     │                → INSERT scrape_requests (lane=fast|slow)
                   │                   │  recovery      → INSERT scrape_requests (action=resume)
                   └─────────┬─────────┘
                             ▼
              data/jobhunt.db (SQLite, WAL): scrape_requests · scrape_runs · jobs …
                 ▲  poll every 1 s                       ▲  poll every 1 s
                 │  "pending request for lane fast?"     │  "pending request for slow / manual?"
       ┌─────────┴──────────┐                   ┌────────┴───────────┐
       │ fast-runner        │                   │ slow-runner        │
       │ (512 MB)           │                   │ (1 GB, shm 512 MB) │
       │ starts fast-lane   │                   │ starts slow-lane + │
       │ scrape processes;  │                   │ manual scrapes;    │
       │ no Chromium        │                   │ Chromium           │
       └────────────────────┘                   └────────────────────┘
       each scrape process checks its own run's status every 2 s and stops on "cancelled"

              data/jobs/<co>/<id>/attachments/*.pdf · data/cache (≤1 GB, swept nightly)
   host cron: 09:30 IST sqlite3 .backup (keep 2) · logrotate   (push alerts deferred)
   laptop:    rsync pull of backup + PDFs + config.yaml, then writes a marker file
```

There are five long-running containers: `caddy`, `api`, `scheduler`, `fast-runner` and `slow-runner`.
* **No Node container.** `vite build` runs at deploy time, and Caddy serves the output.
* **One backend image.** All backend containers share it, built from `backend/Dockerfile` with Chromium installed. Only `slow-runner` launches Chromium. A slimmer image without Chromium for the others is listed under Future Improvements.
* **Separate runner hostnames.** Each runner has a fixed `hostname` (`fast-runner`, `slow-runner`). `scrape_runs.host` therefore records which runner owns a run, which `checkpoint.is_alive` already uses to judge runs on other hosts by heartbeat.
* **Only the database connects them.** No container calls another over the network except Caddy → API.

### Memory budget (4 GB RAM + 2 GB swap)

All figures are estimates; measure them with `docker stats` on the server (see the Verification Plan).

| Part | Limit | Expected use |
|---|---|---|
| OS, Docker, sshd, journald | — | ~350 MB |
| caddy | 64 MB | ~40 MB |
| api (1 uvicorn worker) | 512 MB | 100–150 MB |
| scheduler (tick loop, recovery, request expiry) | 256 MB | ~100–150 MB |
| fast-runner (poll loop + one fast-lane scrape child) | 512 MB | idle ~60 MB; running ~250–300 MB |
| slow-runner (poll loop + one slow-lane or manual child, 2 companies at a time, + Chromium) | 1 GB | idle ~60 MB; running ~150 MB + Chromium 700–900 MB |
| Headroom for the page cache (SQLite reads) | — | ~1.2 GB |

**Who gets killed when memory runs out.**
* Each runner's scrape processes count against that runner's own limit.
* If Chromium pushes `slow-runner` past 1 GB, the kernel kills a process inside `slow-runner` only. The API, the scheduler and the fast lane carry on (goal 5, CUJ 4).
* The scheduler's recovery step sees the interrupted run once its heartbeat is 180 s stale, and writes a resume request that `slow-runner` picks up.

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
* **One worker, one facets cache.** If the API later runs 2 workers, each keeps its own cache and computes the counts once after each change (about 50 ms each).

**New (Q1a):**
* `JobSummary` gains `sort_date`.
* The frontend date column shows `posted_date ?? sort_date`, with no label.
* `posted_date` stays NULL in the database. Feed and export don't change.

### 2. Detail-fetch skip (moved)

Moved to [detail-fetch-skip.md](detail-fetch-skip.md) (author decision D1 B, 2026-12-09). This design leaves Workday's ID-only skip and every other adapter's fetching exactly as they are today.

### 3. Cache and per-job files

* **Nightly cache sweep.** Host cron runs `python -m jobhunt.crawl.cache_sweep` inside a one-off `api` container at 09:45 IST, after the scrape window closes and after the backup (item 52):
  1. Delete files in `data/cache/http` older than the detail-cache lifetime (72 h).
  2. If the folder is still over 1 GB, delete the oldest files until it's under. This step can delete files that haven't expired; a scrape that needed one downloads it again.
* **Cache lifetimes.**
  * Listing pages: 1 hour (unchanged).
  * Detail pages: 72 h, unchanged. The cache is what stops repeat downloads until [detail-fetch-skip.md](detail-fetch-skip.md) ships; that design decides when to shorten it.
* **Per-job folders (Q7).**
  * `storage.py` stops writing `job.json`, `description.txt`, `description.html`, `raw_response.json` and `page.html`.
  * It still writes `attachments/` (the job-description PDFs).
  * `files_dir` stays set only for jobs with attachments.
  * `/jobs/{id}` lists only attachment files.
  * Adapter bugs are reproduced with `crawl/recording.py` fixtures.
* **Existing data on the server.**
  * Copy only `data/jobhunt.db` and `data/jobs/**/attachments/`.
  * Don't copy `data/cache`, `data/scrape` logs, or `jobhunt.db.bak-*` (about 3 GB).

### 4. Scheduler and two runners, coordinated through the database (Q3, Q4, Q6; D2 decided 2026-12-09)

**Roles.**

| Process | Container | Does | Never does |
|---|---|---|---|
| Scheduler | `scheduler` | Keeps the schedule: every minute, plans the next chunk for each idle lane inside the window, writes resume requests for interrupted runs, and expires stale requests | Launch a scrape |
| Fast runner | `fast-runner` | Starts fast-lane scrape processes | Launch Chromium |
| Slow runner | `slow-runner` | Starts slow-lane scrapes and every manual scrape; the only container with Chromium | — |
| API | `api` | Writes manual-start requests; marks runs cancelled; reads run state for the UI | Launch a scrape or run a schedule |

**One new table, `scrape_requests`** (migration in Phase 5):

| Column | Meaning |
|---|---|
| `id` | Request id, returned to the UI |
| `action` | `start` or `resume` |
| `lane` | `fast`, `slow` or `manual` (manual is served by `slow-runner`) |
| `params` | JSON; exact keys in item 33 |
| `status` | `pending` → `claimed` → `started` (or `failed`, or `cancelled` if withdrawn before a runner took it) |
| `run_id` | Filled in by the scrape process when it creates its `scrape_runs` row |
| `claimed_by`, `created_at`, `claimed_at`, `error` | Bookkeeping |

**Starting work.**
1. The scheduler (for a lane) or the API (manual) opens a **locked write transaction** (`BEGIN IMMEDIATE`, which SQLite allows only one of at a time). Inside it, it checks that the lane is free: no active run in that lane, and no request for it that is `pending`, or `claimed` without a run for less than 120 s. A manual start checks **both** lanes, and a manual run or request blocks both lanes. If free, it inserts a `pending` request and commits. Because the check and the insert happen under one lock, a scheduled chunk and a manual scrape can't both get through (this closes the race from Stage 6 F2 / Stage 7 C2).
2. The API replies at once: **202** with the request id, or **409** "a scrape is already running" exactly as today. The UI shows "Starting…" until the run appears, normally within 1–2 s.
3. Each runner loops every `JOBHUNT_RUNNER_POLL_SECONDS` (default 1 s). It first runs a plain read, "any `pending` request for my lane?" (15 µs measured on the real database). Only if one exists does it take the lock, mark the oldest one `claimed`, and commit. Idle runners therefore never write.
4. The runner starts the scrape process with today's `launcher.start` (or `launcher.resume` for `action=resume`), adding `--request-id <id>`.
5. When the scrape process creates its `scrape_runs` row, it sets the request to `started` with that `run_id`. If launching fails, the runner sets `failed` with the error.

**Cancelling.**
* The API sets `scrape_runs.status = 'cancelled'` (what `launcher.cancel` already writes first today). A request still `pending` is cancelled through `POST /scrape/requests/{id}/cancel` (the "Waiting for runner" view has a Cancel button).
* **Expiry.** Every tick, the scheduler marks a `pending` request older than 10 minutes, or a `claimed` one with no run after 120 s, as `failed` with a reason, so a dead runner can't block the lanes indefinitely.
* Each scrape process runs a small watcher that reads its own run's status every 2 s (2 µs measured). On `cancelled` it stops its company tasks, closes the browser, and exits **without** overwriting the status with `interrupted`.
* So a cancel takes effect within about 2 s, on any container, with no signals across containers.

**Recovery.**
* The scheduler's recovery step stays as today: `checkpoint.mark_orphans` marks runs whose heartbeat is more than 180 s stale as `interrupted`.
* For each run that can be resumed, it writes a `resume` request for `lane_of(run)`, or lane `manual` for a manual run (so it resumes only when both lanes are free), instead of launching the resume itself. If the lane is busy, it tries again next tick.
* A runner that restarts finds its old requests already `started`; their runs were marked interrupted by the heartbeat check and get new resume requests.

**Health.**
* Each runner touches `data/runner-<lane>.tick` on every poll; the scheduler touches `data/scheduler.tick` every minute.
* `/healthz` reports the age of each file. A runner whose tick is more than 30 s old is shown as `down`, and the UI shows "waiting for runner" on a request still `pending` after 10 s.

**Laptop and test mode.**
* `make dev` (no Docker): with `JOBHUNT_EMBEDDED_WORKERS=true` (the default outside Docker), the API starts the scheduler tick and one runner thread that serves both lanes, in-process, using the same code. `JOBHUNT_SCHEDULER_ENABLED` still switches the scheduled queue on or off, as today.
* Docker, laptop and server: `JOBHUNT_EMBEDDED_WORKERS=false` on the API; the separate `scheduler`, `fast-runner` and `slow-runner` containers do the work.
* Tests call the runner's `poll_once()` and the scheduler's `tick()` directly, with no threads.

**Why this is fast enough.** Starting a scrape process already takes 1–2 s (Python start-up and imports), so a poll interval of 1 s adds about as much as the start-up itself. Cancel goes from "signal, same machine only" to "within 2 s, from anywhere". The polling load is one 15 µs read per runner per second, about 0.002% of a CPU core.

**Browser (Q4, reconciliation).**
* `planner.py` routes every company that uses Chromium to the slow lane: adapter `generic_browser`, and `html_cards` with `render_list: true` (7 companies). So only `slow-runner` ever launches Chromium.
* `scheduler.LANE_CONCURRENCY["slow"]` drops from 4 to 2.
* `generic_browser.py` adds a process-wide `asyncio.Semaphore(2)` around page use, so at most 2 pages are open.
* One browser per scrape process, as today. `shutdown_browser()` closes it at exit.

### 5. Admin login with a session cookie (Q5, revised 2026-12-09)

This is the same pattern most websites use: log in once, and the browser keeps you logged in with a cookie it sends automatically.

* **Logging in.** `POST /auth/login` takes `{token}` and compares it with `JOBHUNT_ADMIN_TOKEN` in constant time.
  * Wrong token: 401, and the login page says "Invalid token".
  * Right token: the server sets a cookie `jobhunt_session` and returns 204.
* **The cookie.**
  * `HttpOnly`, so page scripts can't read it (a cross-site-scripting bug can't steal it).
  * `SameSite=Strict`, so other websites can't make your browser use it.
  * `Secure` once HTTPS is on (a domain exists). Until then it can't be `Secure`, because the site is plain HTTP; this is an accepted risk while there's no domain, because the token crosses the network unencrypted.
  * Lasts 30 days. Its value is a signed session id (an HMAC of a random id and the expiry, keyed by `JOBHUNT_ADMIN_TOKEN`), so changing the token logs everyone out.
* **Logging out.** `POST /auth/logout` clears the cookie.
* **Checking.** `require_admin` accepts a valid cookie and raises 401 otherwise. It's applied to the `jobs`, `admin`, `analytics` and `scrape_health` routers. `GET /auth/check` (protected) tells the frontend whether it's logged in.
* **The feed stays token-based.** `/feed` is called by another program, not a browser, so it keeps `Authorization: Bearer <JOBHUNT_FEED_TOKEN>`.
* **Open endpoints.** `/health`, `/healthz` and `/auth/login`.
* **Why this fixes Stage 9's R5.**
  * CSV export and PDF attachment links keep working: the browser sends the cookie with ordinary links, unlike a bearer header.
  * The login check is real: it calls the protected `/auth/check`, not the open `/health`.
  * No redirect loop: the frontend sends you to `/login` on a 401 only when you aren't already on `/login`.
  * The token never sits in `localStorage`.
* **Unset token.** If `JOBHUNT_ADMIN_TOKEN` is empty or unset, the laptop works without login, as today. `docker-compose.prod.yml` refuses to start the API without it (the API exits with a clear message when `JOBHUNT_ENV=production` and the token is empty). Empty strings count as unset.
* **Frontend.**
  * A `/login` page with one token field.
  * `lib/api.ts` sends `credentials: 'same-origin'` and no auth header.
  * Caddy serves the frontend and API from the same origin, so CORS isn't needed in production. `cors_origins` stays for the Vite dev server.

### 6. Configuration (old Phase 2 postponed, 2026-12-09)

* **What changes now:** nothing in the code. Adapters keep reading `config.yaml` as they do today.
* **Each environment has its own file.** Every backend container (API, scheduler, both runners) mounts `./config.yaml` read-only at `/app/config.yaml`, with `JOBHUNT_CONFIG_FILE=/app/config.yaml`. The server's copy is the source of truth for the server; the laptop's copy for the laptop.
* **Backups don't overwrite the laptop's file.** `pull_backup.sh` copies the server's `config.yaml` to `data/backup/server-config.yaml`, not over the laptop's own `config.yaml`.
* **Changing a setting on the server.** Edit `config.yaml` on the server. Scrape settings are read when each scrape process starts, so the next chunk picks them up; the schedule window is read on every tick. No rebuild or restart is needed.
* **Later (Future Improvements):** pass `scrape:` settings to adapters as arguments, so tests don't depend on the real `config.yaml`.

### 7. Operations

* **Container entry points.**
  * Use `exec`, so signals reach the process: `exec uv run uvicorn ...`.
  * Set `init: true`, so a tiny init process reaps zombie Chromium processes.
  * Remove `alembic upgrade` and `seed` from the image `CMD`.
* **Deploy (`deploy/deploy.sh`, item 49).** After a manual `git pull`, it checks that the tokens are set, refuses to run inside 00:00–09:00 IST unless `--force`, then:
  1. builds the images (the frontend is built inside the Caddy image)
  2. backs up the database
  3. stops the scheduler and runners
  4. migrates and seeds
  5. starts everything
  6. prunes old images

  Rollback steps are in item 49.
* **Backups (Q8).**
  * Host cron at 09:30 IST (04:00 UTC) runs `sqlite3 .backup` into `data/backup/jobhunt-YYYYMMDD.db` and keeps the 2 newest.
  * `deploy/pull_backup.sh` on the laptop rsyncs `data/backup/`, `data/jobs/**/attachments/` and `config.yaml`, then touches `data/backup/.last_pull` on the server.
* **Observability.**
  * Middleware in `main.py` logs method, path, status and duration for every request.
  * A SQLAlchemy `before/after_cursor_execute` hook logs any query over 200 ms.
  * `GET /healthz` returns:
    * whether the database is readable
    * free disk space and the percentage used
    * how long ago the scheduler last ticked (it touches `data/scheduler.tick` every minute)
    * how long ago each runner last polled (`data/runner-<lane>.tick`), and how many scrape requests are waiting
    * the age of the last backup pull
    * whether auth is on
* **Logs.** Logrotate is configured for `data/scrape/*.log`: daily, 14 copies, compressed.
* **Alerts: deferred (author, 2026-12-09).** No alert script for now. Check `/healthz` by hand after deploys and every few days. Adding a cron script later needs a localhost-only way to reach `/healthz` (see Stage 9 R4).
* **No domain yet.**
  * Caddy listens on port 80 and serves the site by the server's IP address, over plain HTTP.
  * The Caddyfile's site address comes from `JOBHUNT_DOMAIN`, defaulting to `:80`. When a domain is bought, set `JOBHUNT_DOMAIN=jobs.example.com`, point its DNS at the server, publish port 443, and restart Caddy: it gets an HTTPS certificate on its own, and the login cookie becomes `Secure`.
  * Until then, use a long random admin token and avoid logging in over public Wi-Fi.
* **Laptop runs the same layout (goal 10).** `docker compose up` on the laptop starts Caddy, API, scheduler and both runners, like the server. For quick frontend work, `make dev` (Vite and uvicorn without Docker, embedded scheduler) still works.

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

Alternatives B1–B3 moved to [detail-fetch-skip.md](detail-fetch-skip.md).

### Process layout

#### C1: Command table in SQLite (Q3)
*   **Pros**: no new network listener, a record of every command, and commands survive restarts.
*   **Cons**: start and cancel are queued (2–3 s), the UI needs a "queued" state, and commands pile up silently if the scheduler dies.
*   **Reason for Rejection**: First rejected in favour of internal HTTP endpoints. **Adopted 2026-12-09 (author)** in a faster form: polling every 1 s instead of every minute, and the API still replies 202/409 at once. See §4.

#### C1b: Internal HTTP endpoints on each runner (the first chosen version of Q3)
*   **Pros**: starts and cancels in milliseconds rather than within 1–2 s; immediate pid in the reply.
*   **Cons**: two extra HTTP servers, a shared secret, routing by host, two modes for every client call, a "runner unreachable" error path, and a race between the scheduler and the API that it didn't close.
*   **Reason for Rejection**: Rejected by author on 2026-12-09 in favour of database polling. Measured polling cost (15 µs per poll) makes the delay under a second for start and about 2 s for cancel, while removing the network layer.

#### C2: Cooperative cancel, with the API still starting manual scrapes (Q3)
*   **Pros**: the smallest code change.
*   **Cons**:
    * Manual browser scrapes share the API container's memory limit, which breaks goal 5.
    * The API image needs Chromium.
    * Two containers decide lane availability separately, so two scrapes can start at once.
*   **Reason for Rejection**: Rejected by author. It reserves 0.3–1 GB more memory and keeps the lane race.

#### C3: FastAPI/uvicorn for the runners' control servers (moot since 2026-12-09: runners have no server)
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

#### C5: Several uvicorn workers (before the split, and now)
*   **Pros**: a slow request (for example a 60,000-row CSV export, which holds Python's interpreter lock) can't hold up other requests.
*   **Cons**:
    * Before the split: every worker would start its own scheduler, so scrapes would be duplicated.
    * Now: about 100–150 MB per extra worker inside a 512 MB limit on a 4 GB box, a separate facets cache per worker, and interleaved logs, for a single user.
*   **Reason for Rejection**: Rejected by author on 2026-12-09 for now (D5): one worker until the candidate portal brings real traffic.

#### C6: A separate scraper server now
*   **Pros**: Chromium can't affect the API at all.
*   **Cons**: a second server's cost and upkeep, and SQLite can't be shared over a network, so it would need Postgres or an API between the two.
*   **Reason for Rejection**: deferred (from the brief). Reconsider only if out-of-memory kills keep happening after the limits in this design.

#### C8: Scrapes as children of the scheduler, in one 1.8 GB container
*   **Pros**: one fewer hop. The scheduler starts scrapes directly, and three containers instead of five.
*   **Cons**: a Chromium spike can get the scheduler killed along with the scrapes. Scheduling stops until Docker restarts it.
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
*   **Reason for Rejection**: Rejected by author in favour of a token checked inside FastAPI.

#### D2b: Bearer token kept in the browser's `localStorage` (the first version of Q5)
*   **Pros**: no cookies; the same mechanism as the feed token.
*   **Cons**: plain download links (CSV export, PDF attachments) can't send it, so they return 401; any script on the page can read it; it needs extra frontend code on every request.
*   **Reason for Rejection**: Rejected by author on 2026-12-09 in favour of a session cookie, "like all the websites do", which fixes all three problems.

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

*   ~~**Q9: Alert channel.**~~ **Decided 2026-12-08 (author): Telegram. Deferred 2026-12-09: no push alerts in this design.**
    * A host cron script calls `/healthz` every 15 minutes and posts problems to a Telegram bot with `curl`.
    * `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` live in the server's `.env`.
    * Rejected:
      * Email: SMTP credentials on the server, and a risk of spam filtering.
      * A UI banner only: problems would go unseen until the dashboard is opened.

--------------------------------------------------------------------------------

## Non-Functional Requirements

*   **Security & privacy.**
    * Two secrets live in the server's `.env`, which is git-ignored and never committed:
      * `JOBHUNT_ADMIN_TOKEN`
      * `JOBHUNT_FEED_TOKEN`
    * (Telegram settings removed 2026-12-09 with the alerts.)
    * Only Caddy publishes ports.
    * The scheduler and runners listen on no port at all; they only read and write the shared database.
    * Stored files still have their scripts disabled: HTML/SVG/JS are served as `text/plain` (`api/jobs.py`).
*   **Performance.**
    * `/jobs`, `/jobs/facets` and the "new since" count stay under 200 ms on the server while a scrape runs.
    * The request-timing log is the evidence.
*   **Rollout & rollback.**
    * **One deployable phase at a time.** Each phase in the implementation plan is its own commit and can be deployed and checked before the next.
    * **Migrations.** One new migration: Phase 5 (`scrape_requests`). It has a working `downgrade()`.

--------------------------------------------------------------------------------

### Additional Resources

*   [concepts_brief.md](../brainstorms/2026-12-07-hosting-and-matching/concepts_brief.md): analysis, risks and the ranked fix list.
*   [brainstorm_backlog.md](../brainstorms/2026-12-07-hosting-and-matching/brainstorm_backlog.md): follow-up sessions 1–4 are covered by this design.
*   `backend/jobhunt/tools/audit_job_ids.py`: the job-ID audit, results in the brief under fix 8a.
*   `docs/system-design.md`, `docs/database-design.md`, `docs/integration.md`.

### Future Improvements

*   **Pass scrape settings to adapters as arguments (old Phase 2, postponed 2026-12-09).** `ScrapeSettings` built once per scrape process and put on `CompanyRef`; adapters and crawl modules stop reading `config.yaml`. Tests must then pass "India only" explicitly (Stage 9 R6).
*   **Push alerts (deferred 2026-12-09).** A cron script reading `/healthz` through a localhost-only Caddy address, posting to Telegram.
*   **HTTPS.** Buy a domain, set `JOBHUNT_DOMAIN` and `JOBHUNT_COOKIE_SECURE=true`, publish port 443 (item 48).

*   **A slim API image.** A second Dockerfile without Playwright would save about 1.5–2 GB of disk.
*   **Off-site backups.** If the laptop turns out to be off too often, move to restic and a Storage Box.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

*Revised 2026-12-09 after the Stage 9 round-2 review ([stage9-implementation-readiness-round2.md](reviews/scraper-hetzner-readiness/stage9-implementation-readiness-round2.md)). Defaults chosen for that review's two open points: a waiting manual request expires after 10 minutes, and the scheduler container honours `JOBHUNT_SCHEDULER_ENABLED`.*

The plan keeps eight phase numbers (0–7). Phase 0 is done, Phase 2 is postponed, and Phase 3 moved to [detail-fetch-skip.md](detail-fetch-skip.md). Phases 1, 4, 5, 6 and 7 carry code. Each is one commit. Each passes the full test suite (190 tests at commit `e050363`) and ruff, and leaves both `make dev` and the laptop Docker setup working.

**Phase 0: Jobs page speed. Done in `e050363` and applied.**
* `backend/alembic/versions/e3a9c4b7d2f1_jobs_sort_date.py`
* `backend/jobhunt/models.py` (`sort_date` and three indexes)
* `backend/jobhunt/api/query.py` (sort, count)
* `backend/jobhunt/api/jobs.py` (deferred columns, facets cache)
* `backend/tests/test_api.py` (`test_posted_sort_uses_first_seen_day_when_undated`)

### Phase 1: Undated-job display and observability

#### 1. `backend/jobhunt/schemas.py`, `backend/jobhunt/api/feed.py` (Modify)
*   **Proposed Changes**:
    * `JobSummary` gains `sort_date: date | None = None`. `JobDetail` inherits it.
    * `FeedItem` (in `api/feed.py`, a subclass of `JobSummary`) redeclares `sort_date: date | None = Field(default=None, exclude=True)`, so the `/feed/jobs` contract doesn't change.

#### 2. `frontend/src/lib/api.ts` (Modify)
*   **Proposed Changes**: the `Job` type gains `sort_date: string | null`.

#### 3. `frontend/src/pages/Jobs.tsx` (Modify)
*   **Proposed Changes**:
    * The date line shows `Posted ${fmtDate(j.posted_date ?? j.sort_date)}` (Q1a).
    * When both dates are null, it shows "Date not stated".
    * The existing "· first seen …" text on the same line stays.

#### 4. `frontend/src/pages/JobDetail.tsx` (Modify)
*   **Proposed Changes**: the posted-date line uses this order:
    1. `posted_date`
    2. the raw "as written" value
    3. `sort_date`
    4. "Date not stated"

#### 5. `backend/jobhunt/logs.py` (Create), `backend/jobhunt/main.py` (Modify)
*   **Proposed Changes**:
    * `logs.setup_logging()` calls `logging.basicConfig(level=INFO, stream=sys.stdout, format="%(asctime)s %(name)s %(levelname)s %(message)s")`. `main.py` calls it at import. The Phase 5 entry points call it too.
    * HTTP middleware logs `method path status duration_ms` to logger `jobhunt.requests`.
    * A SQLAlchemy `before_cursor_execute` / `after_cursor_execute` listener on `db.engine` logs statements slower than `int(os.environ.get("JOBHUNT_SLOW_QUERY_MS", "200"))` ms to `jobhunt.slowsql`. The threshold is read on every statement, so tests can change it with `monkeypatch.setenv`. The SQL is trimmed to 300 characters.
    * New `GET /healthz` (open, no job data). Its response shape is fixed here and only filled in by later phases:
      ```text
      {
        "db": "ok" | "error",                 # SELECT 1
        "disk_used_pct": 41.7,                # shutil.disk_usage(settings.data_dir)
        "scheduler_tick_age_s": 23.0 | null,  # mtime of data/scheduler.tick
        "runners": {"fast": {"age_s": 0.4 | null, "state": "up" | "down" | "embedded"},
                    "slow": {...}},           # mtime of data/runner-<lane>.tick; down if age_s > 30
        "pending_requests": {"count": 0, "oldest_age_s": null},
        "backup_pull_age_h": 5.2 | null,      # mtime of data/backup/.last_pull
        "auth": false
      }
      ```
      * Phases 1–4: `runners.*.state` is `"embedded"` with `age_s` null, and `pending_requests.count` is 0.
      * Phases 1–5: `auth` is false.
    * `/health` stays as it is.

#### 5a. `backend/jobhunt/api/scheduler.py` (Modify)
*   **Proposed Changes**: each tick touches `data/scheduler.tick`, so `scheduler_tick_age_s` has a writer from Phase 1 on. This moves with the file in Phase 5.

#### 6. `backend/tests/test_health.py` (Modify)
*   **Proposed Changes**:
    * `/healthz` returns exactly the keys above.
    * With no tick or `.last_pull` file, the matching values are null.
    * With `JOBHUNT_SLOW_QUERY_MS=0`, a query writes a `jobhunt.slowsql` log line (checked with `caplog`).

#### 7. `backend/tests/test_api.py` (Modify)
*   **Proposed Changes**:
    * A list item carries `sort_date`, and for an undated job it equals the first-seen day.
    * `/feed/jobs` items have no `sort_date`.

### Phase 2: Configuration boundaries (postponed)

No code in this design. Each environment mounts its own `config.yaml` (item 47). Item numbers 8–13 stay unused.

### Phase 3: Detail-fetch skip (moved)

Items 14–25 moved to [detail-fetch-skip.md](detail-fetch-skip.md).

### Phase 4: Cache sweep and per-job files

#### 26. `backend/jobhunt/storage.py` (Modify)
*   **Proposed Changes**:
    * `_write_files` writes only the attachment downloads into `attachments/`. It no longer writes `job.json`, `description.txt`, `description.html`, `raw_response.json` or `page.html`.
    * The close path (the block that marks missing jobs inactive) no longer reads or writes `job.json`.
    * `_touch_job_json` and its callers are removed.
    * `files_dir` is the job's folder when `row.attachments` is non-empty, and NULL otherwise (cleared on update).
    * The module docstring's file list is updated.

#### 27. `backend/jobhunt/api/jobs.py` (Modify)
*   **Proposed Changes**:
    * `get_job` lists only files under `attachments/`, with names relative to the job folder (`attachments/x.pdf`), as `JobDetail.tsx` builds its links today.
    * `/jobs/{id}/files/{name}` serves only names starting with `attachments/`. Active content types are still served as `text/plain`.

#### 28. `backend/jobhunt/crawl/cache_sweep.py` (Create)
*   **Proposed Changes**:
    * `sweep(cache_dir, max_age_s, cap_bytes, dry_run=False) -> SweepResult(files_deleted, bytes_freed, bytes_left)`:
      1. Delete files whose mtime is older than `max_age_s`.
      2. While the folder is still over `cap_bytes`, delete the oldest files.

      Step 2 can delete files that haven't expired; a scrape that needed one simply downloads it again.
    * CLI: `python -m jobhunt.crawl.cache_sweep [--max-age-hours N] [--cap-gb G] [--dry-run]`.
      * `--max-age-hours` defaults to `crawl.detail_cache_hours` from `config.yaml` (72).
      * `--cap-gb` defaults to 1.
      * The cache folder is `settings.data_dir / "cache" / "http"`.
    * It isn't scheduled by the scheduler. Host cron runs it (item 52).

#### 29. `backend/jobhunt/tools/prune_job_files.py` (Create)
*   **Proposed Changes**:
    * Default mode prints counts and bytes for `job.json`, `description.*`, `raw_response.json` and `page.html` in existing `data/jobs` folders.
    * `--apply` deletes those files and sets `files_dir = NULL` for jobs without attachments.
    * Laptop only. The server never receives these files.

#### 30. `backend/tests/test_cache_sweep.py` (Create); `test_storage.py`, `test_api.py` (Modify)
*   **Proposed Changes**:
    * Sweep: deletes expired files first, then the oldest until under the cap. `--dry-run` deletes nothing.
    * `test_storage.py`:
      * The assertions that read `job.json`, `raw_response.json` and `description.*` are rewritten to assert those files are **not** written.
      * A job with attachments still gets `attachments/` and a `files_dir`.
      * Closing a job writes no file.
    * `test_api.py`: the file-listing and file-serving tests use an `attachments/x.pdf` fixture instead of `job.json` / `description.html`. A request for `job.json` returns 404.

### Phase 5: Scheduler and two runners, coordinated through the database

#### 31. `backend/alembic/versions/<new>_scrape_requests.py` (Create), `backend/jobhunt/models.py` (Modify)
*   **Proposed Changes**:
    * Table `scrape_requests`:

      | Column | Type |
      |---|---|
      | `id` | `INTEGER PRIMARY KEY` |
      | `action` | `TEXT NOT NULL`: `start` or `resume` |
      | `lane` | `TEXT NOT NULL`: `fast`, `slow` or `manual` |
      | `params` | `JSON NOT NULL` (item 33) |
      | `status` | `TEXT NOT NULL DEFAULT 'pending'`: `pending`, `claimed`, `started`, `failed` or `cancelled` |
      | `run_id` | `INTEGER NULL REFERENCES scrape_runs(id)` |
      | `claimed_by` | `TEXT NULL` |
      | `created_at` | `DATETIME NOT NULL` |
      | `claimed_at` | `DATETIME NULL` |
      | `error` | `TEXT NULL` |

    * Index `ix_scrape_requests_status_lane (status, lane, id)`.
    * `down_revision` is the Alembic head when this file is written (today `e3a9c4b7d2f1`). `downgrade()` drops the table.
    * ORM class **`ScrapeRequestRow`**, so it doesn't clash with the existing Pydantic `schemas.ScrapeRequest`.

#### 32. `backend/jobhunt/control/` package: `launcher.py`, `scheduler.py` (moved from `api/`)
*   **Proposed Changes**:
    * `git mv` `api/launcher.py` to `control/launcher.py`, and `api/scheduler.py` to `control/scheduler.py`. Imports are updated.
    * `LANE_CONCURRENCY = {"fast": 8, "slow": 2}`.
    * **Tick, per lane, in this order:**
      1. `scrape_requests.lane_busy_reason(lane)`: skip the lane if it returns a reason.
      2. `next_chunk(...)`: skip the lane if it's empty.
      3. `scrape_requests.submit_start(lane, params)`. Catch `AlreadyRunning` (another writer got there first) and skip.

      The planner therefore runs only for free lanes.
    * **Expiry, every tick:** `scrape_requests.expire_stale()` marks requests `failed`:
      * a `pending` request older than 10 minutes, with error "no runner picked this up within 10 minutes"
      * a `claimed` request with no `run_id` and `claimed_at` older than 120 s, with error "runner claimed this but no scrape started"
    * **Recovery, every tick:**
      1. `checkpoint.mark_orphans(session)`, then commit.
      2. For each run from `checkpoint.resume_targets(session)`: `launcher.check_resumable(session, run.id)`, then `scrape_requests.submit_resume(run.id)`.
      3. `AlreadyRunning` or `NotResumable`: leave the run and try again next tick. This doesn't use up `MAX_AUTO_RESUMES`, which only counts resumes that actually start.
    * `start(queue: bool, recovery: bool)` keeps its arguments, so the queue follows `scheduler_enabled` and recovery follows `auto_resume`, in both Docker and embedded mode.
    * Each tick touches `data/scheduler.tick`.
    * New `next_window_start(now) -> datetime | None`: computed from `config.yaml` `schedule:`; None when no window is configured. Used by `GET /schedule`.

#### 33. `backend/jobhunt/control/scrape_requests.py` (Create)
*   **Proposed Changes**:
    * **Transactions.** Every function opens its own `SessionLocal()`. Functions that write first run `session.connection().exec_driver_sql("BEGIN IMMEDIATE")`, before any other statement on that session, then commit at the end. This takes SQLite's single write lock, so the check-then-insert can't interleave. The existing `busy_timeout=60000` makes a second writer wait rather than fail. Callers never pass in a session that has pending writes.
    * **`lane_busy_reason(lane) -> str | None`.** `lane` is `fast`, `slow` or `manual`. Returns None when the lane is free. A lane is busy when any of these exists:
      * an active run in that lane: `launcher.active_runs` (heartbeat-aware), grouped by `lane_of(run)`, where `None` means manual
      * a request for that lane that is `pending`, or `claimed` with no `run_id` and claimed less than 120 s ago
      * **Manual blocks everything.** `manual` is busy when fast or slow is busy. `fast` and `slow` are each busy while a manual run or manual request is active.
      * **Reason text.** For a run, it's today's text: `scrape run {id} (started {YYYY-MM-DD HH:MM} UTC, trigger {trigger}) is still running`. For a request: `scrape request {id} is waiting to start`.
    * **`submit_start(lane, params) -> int`:** `BEGIN IMMEDIATE`, then `lane_busy_reason(lane)`. If busy, roll back and raise `AlreadyRunning(reason)`. Otherwise insert a `pending` row and return its id.
    * **`submit_resume(run_id) -> int`:** the same, with `action="resume"` and `params={"run_id": run_id}`. The `run_id` column is set at insert, so cancel can find the request. The lane is `lane_of(run)`, or **`manual` when that is None**, so a manual run resumes only when both lanes are free. This matches what `launcher` itself assumes.
    * **`claim_next(lanes: set[str], host) -> ScrapeRequestRow | None`:**
      1. A plain read finds the oldest `pending` request in `lanes`; if there's none, return None.
      2. Otherwise `BEGIN IMMEDIATE`, then `UPDATE … SET status='claimed', claimed_by=host, claimed_at=now WHERE id=? AND status='pending'`.
      3. Return the row if one row changed, or None if another runner won.
    * **Small writers:** `mark_started(request_id, run_id)`, `mark_failed(request_id, error)`, `withdraw(request_id) -> bool` (pending → cancelled; returns False otherwise), `expire_stale()`.
    * **`params` contract**, and how it maps to `launcher.start`:

      | Request | `params` | `launcher.start` call |
      |---|---|---|
      | start, `fast`/`slow` (scheduler) | `{"trigger": "schedule", "companies": [names], "scope": "auto <lane>: N companies, ~M min", "concurrency": LANE_CONCURRENCY[lane]}` | `start(session, trigger, companies, scope, concurrency, lane=<lane>, request_id)` |
      | start, `manual` (API) | `{"trigger": "api", "companies": [names] \| null, "adapters": [tags] \| null, "concurrency": min(requested, 2)}` | `start(session, trigger, companies, adapters, concurrency, lane=None, request_id)` |
      | resume, any lane | `{"run_id": N}` | `launcher.resume(session, N, request_id)` |

      Manual concurrency is **capped at 2**, whatever the request asks for, to fit `slow-runner`'s memory budget.

#### 34. `backend/jobhunt/control/runner.py` (Create); `control/launcher.py` (Modify)
*   **Proposed Changes**:
    * **Lanes and slots.** A slot is one child process at a time.

      | Runner | Lanes it serves | Slots |
      |---|---|---|
      | `fast-runner` | `fast` | `fast` |
      | `slow-runner` | `slow`, `manual` | one shared slot |
      | embedded (`make dev`) | all three | `fast`, plus one shared `slow`/`manual` slot |

    * **`launcher` changes:**
      * `start()` **drops its own lane checks** (`lane_busy`, `child()`, `active_run` at the top of today's `start`). The database decides now, through item 33.
      * It keeps `_lock` and `_procs`. `_procs` is keyed by slot: `"fast"`, or `"slow"` for both slow and manual.
      * New `child(slot) -> (pid, started) | (None, None)` returns that slot's live child.
      * New `check_resumable(session, run_id)` holds today's checks from `resume()`: no such run, `done` or `cancelled`, no plan, still alive. It raises `NotResumable` or `AlreadyRunning`. `resume()` calls it first.
    * **`poll_once()`:**
      1. Touch `data/runner-fast.tick` and/or `data/runner-slow.tick` for the lanes served. Embedded mode touches both.
      2. Work out the free lanes: served lanes whose slot has no live child.
      3. `claim_next(free_lanes, hostname)`.
      4. For `start`: map `params` as in item 33 and call `launcher.start(..., request_id=req.id)`.
      5. For `resume`: `launcher.resume(session, run_id, request_id=req.id)`.
      6. On any exception: `mark_failed(req.id, str(e))`.
    * **`main(lane)`, the Docker entry point:**
      * `setup_logging()`, then loop `poll_once()` every `settings.runner_poll_seconds` (default 1.0).
      * A SIGTERM handler (main thread) sends SIGTERM to each child process group, waits up to 50 s, and exits. Compose gives 60 s.
    * **Embedded mode:** the API lifespan runs `poll_once()` in a daemon thread with a stop `Event` instead of signal handlers, since signals can only be installed in the main thread.

#### 35. `backend/jobhunt/control/scheduler_service.py` (Create)
*   **Proposed Changes**: `setup_logging()`, then `control.scheduler.start(queue=settings.scheduler_enabled, recovery=settings.auto_resume)`, then block until SIGTERM. It has no HTTP server and starts no processes. With `JOBHUNT_SCHEDULER_ENABLED` unset (false), laptop Docker runs recovery only and never starts scrapes on its own.

#### 36. `backend/jobhunt/scrape.py`, `control/launcher.py` (Modify)
*   **Proposed Changes**:
    * `launcher.start` and `launcher.resume` take `request_id: int | None` and pass `--request-id N` to the child process.
    * `scrape.py` takes `--request-id`. Right after `checkpoint.create_run` (or `claim` on resume) it calls `scrape_requests.mark_started(request_id, run_id)`.
    * **Cancel watcher**, an asyncio task next to `_heartbeat`:
      * Every 2 s it reads `scrape_runs.status` for its run.
      * On `cancelled` it cancels the task that runs the company gather in `_scrape_all`.
      * `run()` catches that cancellation as a new `RunCancelled`, then calls `live_progress.stop("cancelled")` and `shutdown_browser()`, writes no reports, and returns normally. So `main()` exits with code 0 and no traceback.
      * `checkpoint.finish` already refuses to overwrite a `cancelled` run, so no change is needed there.
    * **`launcher.cancel(session, run_id)`:**
      * Writes `cancelled` first, as today.
      * Sends a signal only when the child is in this process's `_procs`, as on the laptop.
      * Also withdraws a `pending` resume request whose `run_id` column equals `run_id`.

#### 37. API and frontend for starting, waiting and cancelling
*   **Files:**
    * `backend/jobhunt/api/admin.py`, `backend/jobhunt/schemas.py` (Modify)
    * `frontend/src/lib/api.ts`, `frontend/src/pages/Companies.tsx`, `frontend/src/pages/LiveScrape.tsx` (Modify)
*   **Schemas:**
    * `ScrapeRequestOut {id, action, lane, status, run_id, error, created_at}`
    * `RunnerState {age_s: float | None, state: Literal["up","down","embedded"]}`
    * `ScrapeStatus` gains `request: ScrapeRequestOut | None` (the newest pending or claimed request) and `runners: dict[str, RunnerState]`.
    * The TypeScript types match.
*   **Routes (`admin.py`):**

    | Route | Behaviour |
    |---|---|
    | `POST /scrape` | `submit_start("manual", params)` → **202** `ScrapeRequestOut`; `AlreadyRunning` → **409** with the reason text (the run message is unchanged from today) |
    | `GET /scrape/requests/{id}` | `ScrapeRequestOut`, or 404 |
    | `POST /scrape/requests/{id}/cancel` | `withdraw(id)`: **200** with the request if it was `pending`; **409** "already started; cancel the run instead" with its `run_id` otherwise |
    | `POST /runs/{id}/resume` | `launcher.check_resumable` (`NotResumable` → **409**, as today), then `submit_resume` → **202** `ScrapeRequestOut` |
    | `POST /runs/{id}/cancel` | unchanged: 200 with the run, or **404** for `NotResumable` |
    | `GET /scrape` | built from the database: the active run (`ScrapeStatus.pid` = `scrape_runs.pid`), `request`, and `runners` from the tick files; `log_file` unchanged |
    | `GET /schedule` | `enabled = settings.scheduler_enabled and a window is configured`; `next_run_at = control.scheduler.next_window_start(now)` |
    | `GET /scrape/live` | `api_child_pid` becomes the run's `scrape_runs.pid` |

*   **`Companies.tsx`**, where "Start scrape" lives today:
    * The start mutation now returns `ScrapeRequestOut`, and doesn't write it into the `['scrape-status']` cache.
    * While the request is `pending` or `claimed`, the button area shows "Starting…" and polls `GET /scrape/requests/{id}` every second.
    * After 10 s still `pending`, it shows "Waiting for runner" and a **Cancel** button that calls `POST /scrape/requests/{id}/cancel`.
    * On `started`, it invalidates `['scrape-status']` and shows the existing "Watch live" link.
    * On `failed` or `cancelled`, it stops polling and shows `error` (or "Cancelled").
    * The help text that mentions `JOBHUNT_SCHEDULER_ENABLED` becomes: "Scheduled scraping runs only when `JOBHUNT_SCHEDULER_ENABLED=true` in `.env` (read by the scheduler container, or by the API under `make dev`)."
*   **`LiveScrape.tsx`:** adds a **Cancel run** button for a running run, calling `POST /runs/{id}/cancel`. Today nothing in the frontend calls it.

#### 38. `backend/jobhunt/main.py`, `backend/jobhunt/settings.py` (Modify)
*   **Proposed Changes**:
    * Settings: `embedded_workers: bool = True` (`JOBHUNT_EMBEDDED_WORKERS`) and `runner_poll_seconds: float = 1.0` (`JOBHUNT_RUNNER_POLL_SECONDS`). `scheduler_enabled` and `auto_resume` are unchanged.
    * Lifespan, when `embedded_workers` is true: start the scheduler (`queue=scheduler_enabled`, `recovery=auto_resume`) and the embedded runner thread. When false, start neither.
    * In both cases, log `embedded_workers=<value>` at start-up.
    * `/healthz` fills in `runners` and `pending_requests` (shape in item 5).
    * **Don't run `make dev` and the laptop Docker setup on the same `data/jobhunt.db` at the same time:** that would run two schedulers. The README says so.

#### 39. `backend/jobhunt/planner.py`, `adapters/registry.py`, `adapters/generic_browser.py` (Modify)
*   **Proposed Changes**:
    * `registry.uses_browser(company) -> bool` is true for:
      * adapter `generic_browser`
      * `html_cards` when `custom_json.load_config(slug, "cards")` has `render_list: true` or `paging.next_click`

      Counted on 2026-12-09: 54 `generic_browser`, plus 9 `html_cards` (5 `render_list`, 4 `next_click`, no overlap) = **63 companies**.
    * `planner.py` sends `uses_browser` companies to the slow lane. `SLOW_ADAPTERS` already covers `generic_browser`; the new rule adds the 9 `html_cards`.
    * `generic_browser.py`:
      * A module-level `asyncio.Semaphore(2)` is held around each browser context. Each context holds one page in today's code, so this means at most 2 pages per process. `html_cards` uses the same `_render` / `_click_through`, so it's covered.
      * `_get_browser` raises `AdapterError("browser not allowed in this runner")` when `os.environ.get("JOBHUNT_ALLOW_BROWSER") == "0"`. It's read from the environment, not `Settings`.

#### 40. Server `config.yaml` (a deploy step, not code)
Set on the server only: `schedule.timezone: "Asia/Kolkata"`, `window_start: "00:00"`, `window_end: "09:00"`. The laptop's file keeps its own window. Scrape-health day buckets follow this time zone, so the server's history is bucketed in IST.

#### 40a. Tests for Phase 5
*   **`conftest.py`** sets `JOBHUNT_EMBEDDED_WORKERS=false`, so tests drive `poll_once()` and the tick by hand.
*   **New `backend/tests/test_control.py`** (`launcher.start` stubbed to record calls):
    * **Requests:**
      * `submit_start("fast")` → `pending`; a second one → `AlreadyRunning` with "scrape request … is waiting to start".
      * Manual refused while fast or slow is busy; fast and slow refused while a manual request is pending.
      * Two threads calling `submit_start` for the same lane at once: exactly one succeeds.
    * **Runners:**
      * `poll_once` on `fast-runner` claims only `fast`; on `slow-runner`, `slow` and `manual`, one at a time.
      * Embedded mode runs a fast and a slow child together.
      * `started` gets the run id; a launch error gives `failed`.
    * **Expiry:** a pending request older than 10 min and a claimed one older than 120 s become `failed` with their messages.
    * **Cancel:**
      * `POST /scrape/requests/{id}/cancel`: 200 for pending, 409 after claim.
      * A running run's watcher sees `cancelled` within 2 s, and the final status stays `cancelled`.
    * **Recovery:**
      * A stale fast run gets a `resume` request in lane `fast`; a stale manual run gets one in lane `manual`.
      * A cancelled run gets none.
* **`test_api.py`:**
  * The `POST /scrape` tests (today's lines 241–287, `FakeProc` / `_procs`) are rewritten: 202 plus a pending row; 409 with the run text while a run is active.
  * The lane-guard cases move to `test_control.py`.
  * The `scheduler.next_run()` test (lines 293–315) becomes a `next_window_start` test.
* **`test_checkpoint.py`:**
  * The `recover()` test (lines 119–142) asserts a `resume` request instead of a launched child.
  * Resume after cancel still returns 409, and cancel of a missing run still 404 (lines 155–156).
* **`test_health.py`:** `runners` and `pending_requests` are filled.
* **`test_planner.py`:** `render_list` and `next_click` `html_cards` companies go to the slow lane; slow-lane concurrency is 2.
* **`test_generic_browser.py`** (Create): a third concurrent context waits for the semaphore; `JOBHUNT_ALLOW_BROWSER=0` raises.

### Phase 6: Admin login with a session cookie

#### 41. `backend/jobhunt/api/auth.py` (Create)
*   **Proposed Changes**:
    * **`POST /auth/login {"token": str}`:**
      * When `settings.admin_token` is None (laptop): 204 with no cookie.
      * Otherwise it compares with `hmac.compare_digest`. On a match it sets cookie `jobhunt_session` and returns 204; otherwise 401.
    * **Cookie value:** `"{session_id}.{expiry_unix}.{sig}"`.
      * `session_id`: 16 random bytes, URL-safe base64.
      * `sig = HMAC-SHA256(admin_token, f"{session_id}.{expiry_unix}")`, hex.
      * Attributes: `HttpOnly`, `SameSite=Strict`, `Path=/`, `Max-Age=2592000` (30 days), and `Secure` when `settings.cookie_secure`.
    * **`require_admin`:** parses the cookie, checks the signature with `hmac.compare_digest` and checks the expiry; otherwise 401. When the token is unset, it lets everything through.
    * **`POST /auth/logout`:** deletes the browser's cookie and returns 204. A copied cookie stays valid until it expires or `JOBHUNT_ADMIN_TOKEN` changes. That's an accepted risk for one admin, with no server-side session store.
    * **`GET /auth/check`:** protected; returns 204.
    * **`require_feed`:** checks `Authorization: Bearer` against `settings.feed_token` with `hmac.compare_digest`; open when unset.

#### 42. `backend/jobhunt/main.py`, `backend/jobhunt/settings.py` (Modify)
*   **Proposed Changes**:
    * Settings gain `admin_token`, `feed_token`, `cookie_secure: bool = False` and `env: str = "local"` (`JOBHUNT_ENV`). A validator turns empty strings into None.
    * In the lifespan, if `env == "production"` and either token is None, raise `RuntimeError("JOBHUNT_ADMIN_TOKEN and JOBHUNT_FEED_TOKEN must be set in production")`. The process exits, and Compose shows the error.
    * When `env == "production"`, the app is created with `docs_url=None`, `redoc_url=None` and `openapi_url=None`.
    * Routers:
      * `auth.router` is open.
      * `jobs`, `admin`, `analytics` and `scrape_health` use `dependencies=[Depends(require_admin)]`.
      * `feed` uses `require_feed`.
    * `/healthz` reports `auth: settings.admin_token is not None`.

#### 43. `frontend/src/lib/api.ts` (Modify)
*   **Proposed Changes**:
    * No token is stored or sent by page code. The browser sends the cookie by default.
    * On a 401, redirect to `/login?next=<path>` unless the current path is `/login`.
    * Add `login(token)`, `logout()` and `checkAuth()`.

#### 44. `frontend/src/pages/Login.tsx` (Create), `frontend/src/App.tsx` (Modify)
*   **Proposed Changes**:
    * `Login.tsx`: a password field and a button. On 204 it navigates to `next` only if `next` starts with `/` and not `//` (a path on this site); otherwise to `/`. On 401 it shows "Invalid token".
    * `App.tsx`: adds the `/login` route; on `/login`, no header and no status polling; a "Log out" link in the header.
    * CSV export and attachment links need no change.

#### 45. `backend/tests/test_auth.py` (Create), `backend/tests/conftest.py` (Modify)
*   **Proposed Changes**:
    * `conftest.py` sets `JOBHUNT_ADMIN_TOKEN=''`, `JOBHUNT_FEED_TOKEN=''` and `JOBHUNT_ENV=local` before the app is imported.
    * `test_auth.py` sets tokens with `monkeypatch` and `get_settings.cache_clear()`, and covers:
      * wrong token → 401; right token → 204 plus an `HttpOnly`, `SameSite=Strict` cookie
      * no cookie → 401; a valid cookie → 200
      * a tampered or expired cookie → 401
      * a token change invalidates the cookie
      * logout clears the cookie
      * `/feed/jobs`: feed token → 200; the admin cookie alone → 401
      * `/health`, `/healthz` and `/auth/login` are open
      * with no tokens, everything is open and `auth: false`
      * with no admin token, `/auth/login` returns 204 and no cookie
      * `env=production` with an empty token: `with TestClient(app):` raises `RuntimeError`
      * in production, `/docs` returns 404

### Phase 7: Laptop and server deployment

#### 46. `backend/Dockerfile` (Modify)
*   **Proposed Changes**:
    * `CMD ["uv", "run", "uvicorn", "jobhunt.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]`.
    * Migrations and the seed are no longer run at start-up; see items 49 and 54.
    * Install `procps`, so `checkpoint._pid_alive` has `ps`.

#### 47. `docker-compose.yml` (Rewrite), `docker-compose.prod.yml` (Create)
*   **Two standalone files** with the same services, never used together. Each file declares:
    * `networks: {jobhunt: {}}` and `volumes: {caddy_data: {}}`
    * a YAML anchor `x-backend: &backend` with:
      * `image: jobhunt-backend` and `build: ./backend`
      * `init: true`
      * `env_file: .env`
      * `environment`: `JOBHUNT_DATABASE_URL=sqlite:////app/data/jobhunt.db`, `JOBHUNT_DATA_DIR=/app/data`, `JOBHUNT_CONFIG_FILE=/app/config.yaml`, `JOBHUNT_INPUT_CSV=/app/data/input/companies.csv`
      * `volumes: [./data:/app/data, ./config.yaml:/app/config.yaml:ro]`
      * `networks: [jobhunt]`
      * `logging: {driver: local}`, which rotates container logs (default 100 MB per container)

    | Service | Definition |
    |---|---|
    | `caddy` | `build: {context: ./frontend, dockerfile: ../deploy/Dockerfile.caddy}`; `environment: {JOBHUNT_DOMAIN: "${JOBHUNT_DOMAIN:-:80}"}`, so it's never empty; volumes `./deploy/Caddyfile:/etc/caddy/Caddyfile:ro`, `caddy_data:/data`; `logging: {driver: local}` |
    | `api` | `<<: *backend`; `command: [uv, run, uvicorn, jobhunt.main:app, --host, 0.0.0.0, --port, "8000", --workers, "1"]`; `JOBHUNT_EMBEDDED_WORKERS=false`; no ports |
    | `scheduler` | `<<: *backend`; `command: [uv, run, python, -m, jobhunt.control.scheduler_service]`; `JOBHUNT_EMBEDDED_WORKERS=false` |
    | `fast-runner` | `<<: *backend`; `command: [uv, run, python, -m, jobhunt.control.runner, --lane, fast]`; `hostname: fast-runner`; `JOBHUNT_ALLOW_BROWSER=0`; `stop_grace_period: 60s` |
    | `slow-runner` | `<<: *backend`; `command: [… --lane, slow]`; `hostname: slow-runner`; `shm_size: 512m`; `stop_grace_period: 60s` |

*   **`docker-compose.yml` (laptop):**
    * caddy `ports: ["127.0.0.1:8080:80"]`
    * `JOBHUNT_ENV=local`
    * no memory limits; `restart: "no"`
    * The old `backend` and Vite `frontend` services are removed, and `frontend/Dockerfile` is deleted.
*   **`docker-compose.prod.yml` (server):**
    * caddy `ports: ["80:80"]`; `"443:443"` is added when a domain exists.
    * `restart: unless-stopped` everywhere.
    * `JOBHUNT_ENV=production` on the backend services.
    * Memory, with `memswap_limit` equal to `mem_limit` (so a container is killed at its limit rather than spilling into swap):

      | Service | `mem_limit` |
      |---|---|
      | caddy | 64m |
      | api | 512m |
      | scheduler | 256m |
      | fast-runner | 512m |
      | slow-runner | 1g |

    * `cpu_shares: 512` on both runners.
*   **Build contexts:** `./backend` and `./frontend`, so their existing `.dockerignore` files apply and `data/` is never sent to Docker.

#### 48. `deploy/Caddyfile`, `deploy/Dockerfile.caddy` (Create)
*   **Proposed Changes**:
    * **Caddyfile:** one site block with address `{$JOBHUNT_DOMAIN}`, which Compose sets to `:80` when no domain exists. Inside it:
      * `encode zstd gzip`
      * `handle_path /api/* { reverse_proxy api:8000 }`
      * `handle { root * /srv/frontend; try_files {path} /index.html; file_server }`
    * **`Dockerfile.caddy`**, with build context `frontend/`:
      * stage 1, `node:22-slim`: `COPY package*.json ./`, `RUN npm ci`, `COPY . .`, `RUN npm run build`
      * stage 2, `caddy:2`: `COPY --from=0 /app/dist /srv/frontend`
    * **HTTPS later:**
      1. In `.env`, set `JOBHUNT_DOMAIN=jobs.example.com` and `JOBHUNT_COOKIE_SECURE=true`.
      2. Add `"443:443"` to caddy's ports in `docker-compose.prod.yml`.
      3. Run `docker compose -f docker-compose.prod.yml up -d caddy api` (`restart` doesn't re-read the environment).

#### 49. `deploy/deploy.sh` (Create)
*   **Prerequisite, by hand:** `cd /opt/jobhunt && git pull`. Pulling separately means the script isn't rewritten while it runs.
*   **Script** (`set -euo pipefail`; `C="docker compose -f docker-compose.prod.yml"`):
    1. `grep -Eq '^JOBHUNT_ADMIN_TOKEN=.+' .env && grep -Eq '^JOBHUNT_FEED_TOKEN=.+' .env`, or exit with a message.
    2. Refuse between 00:00 and 09:00 Asia/Kolkata (`TZ=Asia/Kolkata date +%H`) unless `--force`, so deploys don't interrupt the scrape window.
    3. `$C build`
    4. `sqlite3 data/jobhunt.db ".backup data/backup/pre-deploy.db"`
    5. `$C stop scheduler fast-runner slow-runner`. The runners pass SIGTERM to their scrapes, which mark themselves `interrupted`.
    6. `$C run --rm api uv run alembic upgrade head`
    7. `$C run --rm api uv run python -m jobhunt.seed`
    8. `$C up -d`
    9. `docker image prune -f`
*   **Rollback,** written as a comment block at the end of the script:
    * **The migration failed:**
      1. `$C stop`
      2. `cp data/backup/pre-deploy.db data/jobhunt.db && rm -f data/jobhunt.db-wal data/jobhunt.db-shm`
      3. `git checkout <previous sha>`
      4. `$C build && $C up -d`
    * **The app misbehaves after a successful migration:**
      1. On the current commit: `$C run --rm api uv run alembic downgrade -1`
      2. `git checkout <previous sha>`, then `$C build && $C up -d`
      3. Restore `pre-deploy.db` only if the downgrade fails, accepting the loss of writes since the backup.

#### 50. `deploy/backup.sh`, `deploy/pull_backup.sh` (Create)
*   **`backup.sh`** (server):
    * `sqlite3 data/jobhunt.db ".backup data/backup/jobhunt-$(date +%Y%m%d).db"`
    * Keeps the 2 newest `data/backup/jobhunt-*.db` files; `pre-deploy.db` is left alone.
*   **`pull_backup.sh`** (laptop):
    * Variables: `SERVER` (e.g. `jobhunt@1.2.3.4`), `REMOTE_DIR=/opt/jobhunt`, `LOCAL_DIR=./data/backup/server`.
    * `rsync -az $SERVER:$REMOTE_DIR/data/backup/jobhunt-*.db $LOCAL_DIR/db/`
    * `rsync -az --include='*/' --include='*/*/attachments/**' --exclude='*' --prune-empty-dirs $SERVER:$REMOTE_DIR/data/jobs/ $LOCAL_DIR/jobs/`
    * `rsync -az $SERVER:$REMOTE_DIR/config.yaml $LOCAL_DIR/config.yaml`, never over the laptop's own `config.yaml`
    * `ssh $SERVER touch $REMOTE_DIR/data/backup/.last_pull`

#### 51. (Removed: push alerts are deferred.)

#### 52. `deploy/crontab`, `deploy/logrotate.conf` (Create)
*   **`crontab`.** Times are in UTC, because the Hetzner image's cron runs in UTC and may ignore `CRON_TZ`. IST is UTC+5:30.
    ```text
    # 09:30 IST nightly backup
    0 4 * * *  cd /opt/jobhunt && deploy/backup.sh >> data/scrape/cron.log 2>&1
    # 09:45 IST cache sweep
    15 4 * * * cd /opt/jobhunt && docker compose -f docker-compose.prod.yml run --rm api uv run python -m jobhunt.crawl.cache_sweep --cap-gb 1 >> data/scrape/cron.log 2>&1
    ```
*   **`logrotate.conf`:** `/opt/jobhunt/data/scrape/*.log { daily rotate 14 compress missingok copytruncate }`.
*   **Install:** `crontab deploy/crontab` as the deploy user, and `sudo cp deploy/logrotate.conf /etc/logrotate.d/jobhunt`. Both are listed in item 54a.

#### 53. `.env.example` (Modify)
*   **Proposed Changes:** add, with comments:
    * `JOBHUNT_ENV=local`
    * `JOBHUNT_ADMIN_TOKEN=`
    * `JOBHUNT_FEED_TOKEN=`: production needs both tokens; generate them with `openssl rand -hex 32`
    * `JOBHUNT_COOKIE_SECURE=false`
    * `# JOBHUNT_DOMAIN=jobs.example.com`: commented out until a domain exists
    * `# JOBHUNT_EMBEDDED_WORKERS=true`: true for `make dev`; Compose sets false
    * `# JOBHUNT_RUNNER_POLL_SECONDS=1`
    * `# JOBHUNT_SLOW_QUERY_MS=200`

    Keep `JOBHUNT_SCHEDULER_ENABLED`, which is now read by the scheduler container too.

#### 54. `Makefile` (Modify)
*   **Proposed Changes:** add targets:
    * `scheduler`, which runs `python -m jobhunt.control.scheduler_service`
    * `runner LANE=fast|slow`
    * `deploy`, which runs `deploy/deploy.sh`
    * `cache-sweep`
    * `prune-job-files` (dry run unless `APPLY=1`)
    * `docker-migrate`, which runs `docker compose run --rm api uv run alembic upgrade head` then `… python -m jobhunt.seed`, for the laptop Docker setup

#### 54a. `deploy/bootstrap.md` (Create): one-time server setup
Steps, in order, for Ubuntu 24.04 on the Hetzner box:
1. **Packages:** install Docker Engine with the compose plugin, plus `sqlite3`, `rsync` and `logrotate`. Create user `jobhunt`, add it to the `docker` group, and copy your SSH key to it.
2. **Swap:** create a 2 GB swap file, which the memory budget assumes: `fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile`, plus a line in `/etc/fstab`.
3. **Firewall:** `ufw allow 22,80/tcp && ufw enable`. Add 443 when a domain exists.
4. **Repo:** clone to `/opt/jobhunt`, then `mkdir -p data/backup data/input`.
5. **`.env`:** `cp .env.example .env`, then set `JOBHUNT_ENV=production` and the two tokens (`openssl rand -hex 32`).
6. **Server `config.yaml`** with the IST window (item 40).
7. **First data copy,** from the laptop:
   * `sqlite3 data/jobhunt.db ".backup /tmp/jobhunt.db"`, then `rsync /tmp/jobhunt.db jobhunt@server:/opt/jobhunt/data/jobhunt.db`
   * the attachments, with the same rsync filter as item 50 but in the other direction
   * `data/input/companies.csv`

   Don't copy `data/cache`, `data/scrape` or `jobhunt.db.bak-*`.
8. `deploy/deploy.sh --force`
9. `crontab deploy/crontab`; `sudo cp deploy/logrotate.conf /etc/logrotate.d/jobhunt`
10. Check `http://<server-ip>/api/healthz` and log in at `http://<server-ip>/login`.

### Documentation (updated in the phase that changes the code)

#### 55. `README.md`, `docs/system-design.md`, `docs/database-design.md`, `docs/integration.md` (Modify)
*   **Proposed Changes**:
    * the five-container layout and the `scrape_requests` coordination
    * `sort_date` and its indexes
    * the login cookie and the feed token
    * Q1a as a display-only exception to "never guess"
    * the warning against running `make dev` and Docker on the same database
    * corrected counts: 738 companies, about 62k jobs; disk from `du -sh data/*` on 2026-12-08 (cache 5.5 GB, jobs 4.4 GB, database 0.8 GB)

#### 56. `docs/code/backend/**` (Modify/Create)
*   **Modify:**
    * `jobhunt/main.md`, `settings.md`, `schemas.md`, `models.md`, `storage.md`, `planner.md`, `scrape.md`, `checkpoint.md`
    * `api/jobs.md`, `api/feed.md`, `api/admin.md`, `api/README.md`
    * `adapters/registry.md`, `adapters/generic_browser.md`
    * `crawl/README.md`, `tools/README.md`
    * `docs/code/backend/tests/README.md`
    * `docs/code/root-files.md` (Makefile, both Compose files, Dockerfile, `.env.example`)
*   **Move:** `api/launcher.md` and `api/scheduler.md` to `control/`.
*   **Create:**
    * `control/README.md`, `control/scrape_requests.md`, `control/runner.md`, `control/scheduler_service.md`
    * `jobhunt/logs.md`, `api/auth.md`, `crawl/cache_sweep.md`, `tools/prune_job_files.md`

#### 57. `docs/code/frontend/src/**` (Modify/Create)
*   **Modify:** `lib/api.md`, `App.md`, `pages/Jobs.md`, `pages/JobDetail.md`, `pages/Companies.md`, `pages/LiveScrape.md`.
*   **Create:** `pages/Login.md`.

### Verification Plan

*   **Build:**
    * `docker compose build` on the laptop
    * `docker compose -f docker-compose.prod.yml build` on the server; the two files are never combined
    * `cd frontend && npm run build`
*   **Unit tests:** `cd backend && uv run pytest -q`. Each phase keeps the full suite passing; there are 190 tests at commit `e050363`.
*   **Static analysis:**
    * `uv run ruff check .` and `uv run ruff format --check .` in `backend/`
    * `npm run lint` in `frontend/`
*   **Migration round trip:** on a copy of `data/jobhunt.db`, run `alembic upgrade head`, then `downgrade -1`, then `upgrade head`, plus `PRAGMA integrity_check`.
*   **Laptop, after Phase 7:**
    1. `make docker-migrate && docker compose up` starts caddy, api, scheduler, fast-runner and slow-runner. The site works at `http://localhost:8080`.
    2. The API log shows `embedded_workers=false`.
*   **Server, once, after Phase 7:**
    1. `nmap` from outside shows only port 80 (and 443 once a domain exists).
    2. `/api/jobs` without the cookie returns 401. After logging in, the Jobs page, CSV export and a PDF attachment all load.
    3. `/api/healthz` shows `auth: true`, `scheduler_tick_age_s` under 120, and both runners `up`.
    4. **During a browser chunk:**
       * `docker stats` shows `slow-runner` under 1 GB and `fast-runner` under 512 MB.
       * The request-timing log shows `/jobs`, `/jobs/facets` and the "new since" count under 200 ms.
    5. **OOM watch for the first 14 days:** `journalctl -k | grep -i 'killed process'` and `docker events --filter event=oom`. Two or more kills in `slow-runner` mean raising it to 1.2 GB.
    6. **Manual scrape:**
       * After clicking "Start scrape", the request reaches `started` within 2 s.
       * The run's `scrape_runs.host` is `slow-runner`.
       * `docker top api` shows no `scrape.py` process.
    7. **Cancel:** clicking "Cancel run" on the live page ends the run within 3 s, with final status `cancelled`.
    8. **Runner outage:**
       * Stop `slow-runner` and start a manual scrape. After 10 s the UI shows "Waiting for runner", and `/healthz` shows `slow` as `down`.
       * Cancel from the UI marks the request `cancelled`.
       * Start `slow-runner` again: a new request is claimed within 2 s of its first tick.
    9. **Scheduler outage:** stopping `scheduler` makes `scheduler_tick_age_s` pass 300.
*   **Measurements to keep:**
    * `company_runs.requests` per company for the 7 days before the Phase 4 deploy, as the "before" baseline for [detail-fetch-skip.md](detail-fetch-skip.md)
    * `du -sh data/cache data/jobs` weekly for the first month (goal 4)

--------------------------------------------------------------------------------

*Drafted with EGM*
