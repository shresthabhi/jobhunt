# Stage 5: Initial Zoom Out Review

* **Target:** [docs/designs/scraper-hetzner-readiness.md](docs/designs/scraper-hetzner-readiness.md) (full file, 1,169 lines; split at line 726)
* **Context given to reviewers:** `concepts_brief.md`, `brainstorm_backlog.md`, read access to the codebase
* **Reviewers:**
  * `egm-zoom-out`, with `zoom-out-standard`
  * `egm-inventive-catalyst`, in REVIEW mode
* **Date:** 2026-12-08

**Verdict.** No blockers. Both reviewers confirmed the code claims the design depends on:
* `known_ids` and the Workday skip
* the `listing_only` path in `storage.py:179`
* `_incremental_hints`
* the five adapters that read `load_user_config()`

The main concerns are:
* the size of the process and control layer
* work that doesn't serve the hosting goal
* several trade-offs the design treats as unavoidable that aren't

## Checks done by the review lead

Before writing this report, I checked these against the code and the database:

| Reviewer claim | Result |
|---|---|
| `MAX_AUTO_RESUMES = 5`, so a company that keeps running out of memory can use up every resume of its run (Inventive finding 3) | **Confirmed**: `checkpoint.py:46` and `:229` |
| Some boards put the job ID in the query string, so dropping the query makes URLs identical (Inventive finding 6) | **Confirmed**. `coditas.yaml:25` builds `?jobId={jobId}`. In the database, **26 company/URL-path groups** hold more than one job whose URLs differ only in the query string |
| Children don't survive a container restart (Inventive, factual note) | **Accepted**. Stopping a container kills every process in it. Recovery through stale heartbeats still works, but item 32's wording is wrong |

---

## Zoom Out findings (`egm-zoom-out`)

### Z1. Major: the process layout and control layer cost more than they return
* **Where:** Technical Plan §4, Q3, C1/C8/C9, Phase 5 (items 31–40a), Goal 7.
* **Problem:**
  * The plan has five containers, two custom HTTP control servers, a shared secret, routing by host, a 503 path, and a client with an embedded and a remote version of every function.
  * The main reason the scheduler must leave the API is Goal 7 (two uvicorn workers). Nothing shows that's needed: one user, `/jobs` at 17 ms.
  * The real need is memory isolation for Chromium. That can be done with `oom_score_adj` in one worker container.
  * Lane and run state already live in SQLite (`active_runs`, heartbeats). `cancel` already writes `status=cancelled` before it signals the process.
* **Suggested change:**
  * Justify Goal 7 with a measured need, or drop it.
  * Re-evaluate C8 (scrapes as children of the scheduler) with `oom_score_adj`.
  * If two runners stay, read lane state from the database. Make cancel a database status that the scrape child checks on its heartbeat. That removes `/cancel`, most of `/status`, and host routing.
  * Add a memory comparison as an explicit alternative.

### Z2. Major: Phase 2 (configuration boundaries) isn't needed to move to Hetzner
* **Where:** Problem 6, Goal 8, §6, Phase 2 (items 8–13).
* **Problem:**
  * The server can have its own `config.yaml`. The brief ranks fix 11 low priority.
  * Phase 2 adds a second config source (environment variable overrides) and settings that nothing needs per environment.
  * Q8 / item 50 rsyncs the server's `config.yaml` to the laptop, so it's unclear which copy is the source of truth.
* **Suggested change:**
  * Defer Phase 2, or cut it to what Phase 3 needs: `countries` and `skip_known_details` placed on `CompanyRef` by `scrape.py`, with no environment variables.
  * State which `config.yaml` is the source of truth.

### Z3. Major: the skip touches 13 adapters before any gate passes, and the benefit is never measured
* **Where:** Problem 2, Goal 2, §2 "Turning it on", Phase 3 (items 19, 21, 23, 24).
* **Problem:**
  * The skip ships as an empty list, yet all 13 adapters change and get a second fixture recording in one phase.
  * Problem 2 never says how many requests are wasted, or by which adapters.
  * The skip can be turned on from three places.
* **Suggested change:**
  * Rank adapters by `company_runs.requests` and 429 counts, and put the numbers in Problem 2.
  * Phase 3 ships `detail_decision`, Workday, and the 2–3 adapters with the most requests. Add the rest one PR at a time.
  * Keep only the adapter list and the per-company setting.

### Z4. Nit: undated jobs render as "Posted 27 Nov · first seen 27 Nov"
* **Where:** Q1a, Phase 1 item 3.
* **Suggested change:** within the author's decision, show only the date for undated jobs: no "Posted" prefix, and no repeated first-seen date.

### Z5. Nit: leftover "due for refresh" wording
* **Where:** Goal 2, CUJ 2.
* **Problem:** Q2 removed refresh by age, but both sections still mention it.
* **Suggested change:** "new jobs plus `id_mismatch` refetches".

### Z6. Nit: the cache sweep contradicts itself and uses a different scheduler
* **Where:** §3, items 28 and 31.
* **Problem:**
  * The 1 GB cap deletes the oldest files whatever their age, which contradicts "only deletes expired files".
  * The sweep is scheduled in APScheduler, while every other maintenance job uses host cron.
* **Suggested change:** fix the wording, and run the CLI from host cron.

### Z7. Nit: `/healthz` overlaps with the existing `/health`
* **Suggested change:** extend `/health`, or retire it.

### Z8. Nit: a renamed scheduler flag
* **Where:** item 37 replaces `scheduler_enabled` with `JOBHUNT_EMBEDDED_QUEUE`, which means the same thing.
* **Suggested change:** keep the existing flag.

### Z9. Nit: the frontend is built on the 4 GB server
* **Where:** item 49 step 2.
* **Problem:** it needs Node installed on the server, and can compete with a running scrape for memory.
* **Suggested change:** build in a multi-stage Docker build (a Node stage, then a Caddy stage), or on the laptop.

### Z10. Nit: line numbers and normalisation details in the architecture sections
* **Suggested change:** refer to functions, not line numbers, and keep the normalisation rules in item 16 only.

### Z11. Nit: document structure
* **Problem:** C7 comes after C11, and there are two Open Questions sections, both with every question already decided.
* **Suggested change:** merge them into one "Decisions" section.

---

## Inventive Catalyst findings (`egm-inventive-catalyst`)

The reviewer found real false compromises, so "No false compromise detected" doesn't apply.

### I1. Major: slow-lane concurrency 2 and a fixed 00:00–09:00 window conflict with Goal 1
* **Where:** Q4/C11, Q6/D3, Goal 1.
* **False compromise:**
  * If Goal 1 holds (`/jobs` under 200 ms *while scraping*), daytime overlap costs nothing.
  * Lowering concurrency to 2 for the whole lane also throttles Workday and SmartRecruiters, which make plain HTTP requests, to protect against Chromium.
* **Transforms:**
  * (a) Allow up to 4 slow-lane companies, but only 1–2 browser companies at once (a "browser token").
  * (b) Make 09:00 a soft end. Lanes with backlog continue while `/jobs` p95 and the runner's memory stay under thresholds.
* **Liabilities:** another admission rule to test; finish times are less predictable; reading cgroup memory ties the code to the container runtime; latency-driven admission needs hysteresis.

### I2. Major: the refresh rule is all-or-nothing
* **Where:** Q2/B2, §2 "Refresh". The brief's fix 8a asked for a refresh rule.
* **Transforms:**
  * Where a board's listing carries a modified timestamp, add it to the `detail_decision` comparison. It costs no requests.
  * Otherwise, refetch a rotating slice each day, `hash(job_id) % N == day % N` with N about 60–90 (about 1–1.5% a day). Use a per-run budget that drops to 0 when the company returns 429s, and log the reason as `refresh_rotation`.
* **Liabilities:**
  * Which adapters expose a timestamp is unverified; each needs checking against its fixtures.
  * The rotation adds a small, steady stream of requests.

### I3. Major: an out-of-memory kill costs more than "a resume"
* **Where:** the memory budget's accepted risk, CUJ 4.
* **False compromise:**
  * `checkpoint.claim()` puts the company that was in flight first again.
  * After 5 resumes (`MAX_AUTO_RESUMES`, confirmed), the rest of the chunk drops out of automatic recovery.
  * A browser company that always runs out of memory exhausts the budget.
* **Transform:**
  * Record which companies were in flight when a run is interrupted.
  * After 2 interrupts with the same company in flight, mark it FAILED ("suspected OOM") and continue.
  * Optionally, retry it alone (concurrency 1, page limit 1).
* **Liabilities:** a small write per company start; a neighbour's memory spike can be blamed on the wrong company; one more status on the scrape health page.

### I4. Major: backups. The reason for rejecting Hetzner backups no longer applies
* **Where:** Q8/D5.
* **False compromise:** the design already writes a consistent `sqlite3 .backup` file nightly and keeps two. So any disk snapshot contains a consistent backup, even if the live database is mid-write.
* **Transform:**
  * Turn on Hetzner backups as an extra copy, and keep the laptop pull.
  * Restore from `data/backup/jobhunt-*.db`, never from the live file.
* **Liabilities:** about 20% more per month; the same provider and account; the schedule is set by Hetzner.

### I5. Major: production auth fails open, with no alert
* **Where:** Q5, §5 "No token set means auth is off", §7 alerts.
* **False compromise:** one missing `.env` line exposes every admin route, and `alert.sh` doesn't check `auth`.
* **Transform:**
  * When `JOBHUNT_CONTROL_URL != embedded` (production), refuse to start without `JOBHUNT_ADMIN_TOKEN` / `JOBHUNT_INTERNAL_TOKEN`.
  * Add `auth == false` to the alert conditions.
* **Liabilities:** a misconfigured server shows up as downtime rather than exposure, so the startup error needs a clear message; "production" gets tied to one setting, which needs documenting.

### I6. Major: dropping the URL query string breaks the collision guard
* **Where:** §2 comparison rule, item 16.
* **False compromise:**
  * Some boards put the job ID in the query string (confirmed: `coditas.yaml`, plus 26 groups in the database).
  * For those boards, one of the three safety-net checks silently does nothing.
* **Transform:**
  * Strip only known volatile parameters (`utm_*`, `session`, `sid`, `src`, …), sort the rest, and allow a per-company override.
  * Gate test 3 checks that the result is stable.
* **Liabilities:** the list needs upkeep. A missed volatile parameter causes false `id_mismatch` refetches, which is the safe direction to fail in.

### I7. Nit: sending every manual scrape to `slow-runner` and requiring both runners idle
* **Where:** "Manual scrapes with two runners", C10.
* **False compromise:**
  * The lane rule already exists (`planner.py`, `launcher.lane_of`).
  * A one-company HTTP manual scrape uses the Chromium memory budget and blocks both lanes.
* **Transform:**
  * If every company is fast-lane, send the scrape to `fast-runner`.
  * Require only the target runner to be idle.
* **Liabilities:** two code paths for manual scrapes; manual scrapes no longer run alone, which changes today's behaviour.

### I8. Nit: the 1 GB cache cap is enforced only once a night
* **Transform:**
  * Enforce the cap when `PoliteClient` writes, evicting expired files first, then the oldest overall.
  * Keep the nightly sweep as a backstop, and correct the wording (duplicates Z6).
* **Liabilities:** slightly slower writes; some risk of evicting a page a running scrape is about to reuse.

### Factual correction
* **Item 32 is wrong:** scrape children do **not** survive a container restart. They do survive only the runner's control-server process exiting. Recovery through stale heartbeats still holds.

---

## Summary

| ID | Severity | Topic | Conflicts with an author decision? |
|---|---|---|---|
| Z1 | Major | Five containers and the control layer vs `oom_score_adj` | Yes: contradiction 6, Q3, two runners |
| Z2 | Major | Defer or shrink Phase 2 | No |
| Z3 | Major | Roll out the skip by measured volume | No |
| I1 | Major | Browser token instead of lane concurrency 2; soft 09:00 end | Yes: contradiction 7, Q6 |
| I2 | Major | Refresh rule: timestamps or a rotating slice | Yes: Q2 |
| I3 | Major | Mark a company that repeatedly runs out of memory as FAILED | No |
| I4 | Major | Hetzner backups as an extra copy | Yes: Q8 |
| I5 | Major | Production must fail closed without tokens | Refines Q5 |
| I6 | Major | URL query normalisation breaks the guard | No (a defect) |
| Z4–Z11, I7, I8 | Nit | Wording, structure, flags, frontend build, manual-scrape routing, cache cap | I7 contradicts the manual-scrape decision |

**Defects in the document, not choices:**
* I6 (URL normalisation)
* I3 (the out-of-memory "costs a resume" claim)
* the item 32 restart claim
* Z5 and Z6 (internal contradictions)
