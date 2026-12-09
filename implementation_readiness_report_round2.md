# Stage 9: Implementation Readiness Test, round 2 (re-audit)

* **Target:** [docs/designs/scraper-hetzner-readiness.md](docs/designs/scraper-hetzner-readiness.md), lines 702–1072 (Detailed Implementation Plan). Phase 3 is out of scope: it moved to [detail-fetch-skip.md](docs/designs/detail-fetch-skip.md).
* **What changed since round 1:**
  * coordination through the database (`scrape_requests`)
  * a login cookie
  * Phase 2 postponed, and Phase 3 moved out
  * alerts removed
  * two separate Compose files
  * one API worker
* **Reviewers:** all completed.

  | Reviewer | Blockers | Majors | Nits |
  |---|---|---|---|
  | `egm-implementation-readiness` | 0 | 19 | ~10 |
  | `egm-codebase-details` | 2 | 17 | 13 |
  | `egm-style` | 1 | 21 | 12 |

* **Date:** 2026-12-09
* **Re-audit cap:** this is Stage 9's one allowed re-audit. Remaining findings get resolved or accepted, not reviewed again.

## Verdict

**Not ready, but close.** The redesign fixed most of round 1's structural problems. What's left are three blockers inside the new coordination code, plus detail gaps, most of which only need text added to the plan.

| Round-1 finding | Status now |
|---|---|
| R1, R7 (skip comparison, fixture tool) | Moved to the skip design |
| R2 (Compose overlay exposes old services) | **Resolved:** two separate files |
| R3 (embedded mode in production) | **Resolved:** no internal HTTP; the API sets `EMBEDDED_WORKERS=false` |
| R4 (alert script can't reach `/healthz`) | **Resolved by removal.** Stale "an alert fires" text remains in Q8 and CUJ 6 |
| R5 (login and downloads) | **Resolved:** login cookie, `/auth/check`, redirect-loop guard |
| R6 (Phase 2 breaks tests) | **Resolved:** postponed |
| P1-a, P5-a, P5-d, P5-e, P5-g, P6-a, P7-c | **Resolved** |
| P1-b logging setup, P4-a storage tests, P7-a seeding, P7-b server bootstrap | **Still open** |
| P1-c, P4-b, P5-b, P5-c, P5-f, P7-d | **Partly resolved** |

## Checks done by the review lead

| Claim | Result |
|---|---|
| A manual run is resumed in the wrong lane (B1) | **Confirmed.** `lane_of()` returns `None` for manual runs (`launcher.py:62-67`), and `launcher.resume` passes that lane to `start` (`launcher.py:174`). With `lane=None`, `start` refuses whenever **any** run is active (`launcher.py:118-124`), even on the other runner |
| "Start scrape" is in `Companies.tsx`, not `LiveScrape.tsx` (B2) | **Confirmed.** `Companies.tsx:37` posts to `/scrape` and expects a `ScrapeStatus` |
| The frontend has no Cancel button | **Confirmed.** No frontend code calls `/runs/{id}/cancel` |
| `checkpoint.finish` already protects a cancelled run | **Confirmed** (`checkpoint.py:190-195`). Item 36's extra guard isn't needed |
| The repo root has no `.dockerignore` | **Confirmed.** A Caddy build from the repo root would send `data/` (about 11 GB) to Docker |

---

## Blockers

| ID | Item | In plain terms | Fix | Raised by |
|---|---|---|---|---|
| **B1** | 32–34, 36 | **Resuming a manual run can loop every minute.** The request is filed under the slow lane, so the database check lets it through. But `launcher.start` still applies its old "manual means nothing else may run" rule, so it fails whenever the fast lane is busy. Recovery then files a new request each minute. | Resume manual runs under lane `manual`, which needs both lanes free, as the database check already treats them. Remove `launcher.start`'s own lane checks, because the database check now decides. Say what recovery does after a failed resume (wait for the next tick, and don't count it toward `MAX_AUTO_RESUMES`). | codebase B1, readiness (major) |
| **B2** | 37 | **The plan edits the wrong page.** "Start scrape" lives in `Companies.tsx`. After the change, its reply `{request_id}` would be stored as if it were a scrape status, so the buttons would re-enable and "scrape finished" detection would break. | Name `Companies.tsx` for the "Starting…" and "Waiting for runner" flow. Add a `ScrapeRequestOut` type to `schemas.py` and `api.ts`. Remove `LiveScrape.tsx` from item 37 unless it changes. | codebase B2, readiness (major) |
| **B3** | 33, 36, 37 | **A manual start that's still waiting can't be cancelled, and it blocks everything.** A waiting request has no run id yet, so `/runs/{id}/cancel` can't reach it. A waiting manual request counts as busy for **both** lanes, so if `slow-runner` is down, all scheduled scraping stops. A request claimed by a runner that then crashed is never marked failed. | Add `POST /scrape/requests/{id}/cancel`, which withdraws a pending request, plus a Cancel button in the "Starting…" view. Each scheduler tick marks pending requests older than 10 minutes, and claimed ones older than 120 s with no run, as `failed` with a reason. | style B1, codebase M6, readiness (nit) |

## Majors (deduplicated)

### Phase 5: coordination through the database

| ID | Finding | Fix |
|---|---|---|
| P5-1 | **How `BEGIN IMMEDIATE` is issued isn't specified.** SQLAlchemy and pysqlite already open their own transaction, so a raw `BEGIN IMMEDIATE` fails with "cannot start a transaction within a transaction", for example in `recover()` after `mark_orphans` writes. The "exactly one start succeeds" test depends on this. | Use a fresh session per call, and `conn.exec_driver_sql("BEGIN IMMEDIATE")` before any read on it. The existing `busy_timeout=60000` applies. |
| P5-2 | **The `params` contract and its mapping to `launcher.start` aren't defined.** `adapters` is missing, the scheduler's `scope="auto <lane>: …"` is missing (`lane_of` depends on it), and manual concurrency contradicts itself: item 32 says 2, while the API still accepts and passes up to 16. | Give the exact keys for each action and lane and how they map to arguments. Manual concurrency is capped at 2. |
| P5-3 | **`submit_resume` skips today's resume checks** (no such run, done or cancelled, no plan, still alive), so resuming a cancelled run would return 202 instead of the 409 that `test_checkpoint.py:155` expects. | Move the checks into a `launcher.check_resumable()` that both the API and the runner call. |
| P5-4 | **The tick order is wrong, and two items contradict each other.** Item 32 says `submit_start` "returns busy"; item 33 says it raises. As written, the planner, which reads every `company_runs` row, would run every minute even for busy lanes. | The tick checks whether the lane is busy, then plans the chunk, then submits, catching `AlreadyRunning`. |
| P5-5 | **Runner lane slots are undefined.** It's unclear which child blocks which lane on `slow-runner` (slow and manual) and in embedded mode (all three), and which heartbeat file the embedded runner touches. `launcher.child(lane)` doesn't exist today. | Slow and manual share one slot; embedded mode has one slot per lane. Embedded mode touches both heartbeat files. Add `launcher.child(lane)`. |
| P5-6 | **The cancel watcher's way of stopping isn't specified.** Cancelling tasks raises `CancelledError` out of `asyncio.run`; the live view would show "interrupted"; `shutdown_browser()` only runs on the success path. | The watcher sets an event and cancels the gather in `_scrape_all`; `run()` catches a new `RunCancelled`, calls `live_progress.stop("cancelled")` and `shutdown_browser()`, and returns normally. |
| P5-7 | **Name clash.** `schemas.ScrapeRequest` already exists and is imported in `admin.py`. | Name the ORM class `ScrapeRequestRow`. |
| P5-8 | **Existing tests that will break aren't listed:** `test_api.py:241-315` (POST `/scrape` with a fake process, lane guards, `next_run`) and `test_checkpoint.py:119-142` (`recover` starting a child). | List each test and its new assertions. |
| P5-9 | **`/schedule` and `/healthz` details.** `next_run()` is always None in the API process. `enabled` isn't tied to a setting. The `runners` field changes type between Phase 1 and Phase 5, and `test_health.py` isn't in 40a. The tick file is touched even when no window is configured. | Define the `/healthz` shape once (each runner: `age_s` and `up`/`down`/`embedded`; `pending_requests` with count and oldest age), add `test_health.py`, and compute `next_run_at` from `config.yaml` in a new function. |
| P5-10 | **The Docker scheduler ignores `JOBHUNT_SCHEDULER_ENABLED`**, so the laptop's Docker setup always runs the queue. | Have `scheduler_service` honour `scheduler_enabled` and `auto_resume`, and write the help text for `Companies.tsx`. |

### Other phases

| ID | Finding | Fix |
|---|---|---|
| O-1 | **Logs:** no handler or level is set for the request-timing and slow-SQL logs; `JOBHUNT_SLOW_QUERY_MS` isn't specified. The scheduler and runner entry points need the same setup. (Still open from round 1, P1-b.) | Call `logging.basicConfig(INFO)` in each entry point, and read the threshold from the environment on each query. |
| O-2 | **Storage tests (round-1 P4-a):** the close path still writes `job.json`; `test_api.py:65,173,182` and `test_storage.py` rely on `job.json`. | List both files, remove the close-path write, and keep attachment names relative (`attachments/x.pdf`). |
| O-3 | **Sweep and prune details (round-1 P4-b):** the sweep's default age, folder (`data/cache/http`) and a flag that actually deletes aren't given. §3, the roles table and the memory table still say "scheduler at 09:30", while item 52 says host cron at 09:45. A host cron job can't run Python directly. | Default 72 h and 1 GB; add `--apply`; the cron line is `docker compose -f docker-compose.prod.yml run --rm api uv run python -m jobhunt.crawl.cache_sweep`. Fix the three stale places. |
| O-4 | **The feed contract changes:** `FeedItem` inherits `JobSummary`, so `/feed/jobs` gains `sort_date`. That contradicts "feed unchanged". | Exclude the field from `FeedItem`, or record the change in `integration.md`. |
| O-5 | **Caddy never gets `JOBHUNT_DOMAIN`**, so HTTPS can't be switched on. An empty `JOBHUNT_DOMAIN=` may also produce an empty site address. "Restart" doesn't reload environment variables. | Give `caddy` `environment: JOBHUNT_DOMAIN: ${JOBHUNT_DOMAIN:-}`, keep the line commented out in `.env.example`, and use `up -d caddy api`. |
| O-6 | **The Caddy build context would upload `data/`.** The repo root has no `.dockerignore`. | Use `context: ./frontend` with `dockerfile: ../deploy/Dockerfile.caddy`, or add a root `.dockerignore`. Delete `frontend/Dockerfile`. Declare `volumes: caddy_data` and `networks: jobhunt`. |
| O-7 | **Docker container logs grow without limit:** stdout from the API, scheduler and runners is never rotated. | Set `logging: {driver: local}` on every service in both files. |
| O-8 | **No seed or migration step (round-1 P7-a):** `deploy.sh` has no seed step, and the laptop's Docker setup now has no migration step. | Add `run --rm api uv run python -m jobhunt.seed` to `deploy.sh`, and a `make docker-migrate` target for the laptop. |
| O-9 | **No server bootstrap (round-1 P7-b):** host packages, the **2 GB swap file** the memory budget assumes, the repo path, `.env` with generated tokens, the first copy of the data, installing the crontab and logrotate, the cron user, the firewall. | Add a "Server bootstrap (once)" item. |
| O-10 | **`pull_backup.sh` is underspecified:** no server address or paths, no laptop destination for attachments, the server's `config.yaml` would overwrite the laptop's copy, and no rsync filter is given. | Use variables `SERVER`, `REMOTE_DIR` and `LOCAL_DIR`; save to `data/backup/server/`; give the filter. |
| O-11 | **Cron and logrotate:** `CRON_TZ` may be ignored by Debian's cron; logrotate paths are relative. | Write UTC times (`0 4`, `15 4`), use absolute paths, and add the install commands. |
| O-12 | **Verification steps** layer the two Compose files for the build; assume `docker top` shows threads (it shows processes); expect "within 1 s" right after a container start; check "repeated OOM kills" with `docker stats` (it can't show them); and mention "scheduler reachable", which no longer exists. | Rewrite steps 3–9: separate builds, `journalctl -k`/`docker events --filter event=oom`, runner `up`/`down`. |
| O-13 | **Stale documentation lists (items 56 and 57):** pages from Phases 2 and 3 are still listed, and changed pages are missing (`checkpoint`, `registry`, `generic_browser`, `root-files`, `Companies`, `LiveScrape`). | Rebuild both lists from items 1–54. |
| O-14 | **Stale text elsewhere:** Q8 and CUJ 6 still mention alerts; §7's deploy steps still use `npm ci` on the host and Compose without `-f`; "lazy-loaded pages" has no implementing item; the `html_cards` counts say 7 in two places (the code has 5 `render_list` + 4 `next_click`). | Correct each one. |

### Phase 6: login cookie (nits only)

* Validate `next` as a path on the same site, so the login page can't redirect elsewhere.
* Compare the cookie's HMAC with `hmac.compare_digest`. Use the HMAC input `f"{session_id}.{expiry}"`.
* Define what `/auth/login` does when no admin token is set (204 with no cookie).
* Say where "refuses to start" happens (in the lifespan) and how the test observes it (`with TestClient(app)`).
* `/docs` and `/openapi.json` stay open; decide whether to protect them.
* Logout only clears the browser's copy of the cookie.

## Nits (grouped)

* **Type names and numbering:**
  * the frontend type is `Job`, not `JobSummary`
  * item "40a"
  * verification steps are numbered 7, 9, 8
  * "eight phases" (only six carry code)
* **Data model:**
  * `scrape_requests` column types and the full list of statuses
  * `mark_started` and `mark_failed` are missing `session`
  * `claim_next` doesn't say what it returns on a lost race
  * the migration's parent should be "the current head", not a fixed id
* **Naming:**
  * `lane_free` reads backwards; rename it `lane_busy_reason`
  * `control/requests.py` looks like the `requests` library
  * `active_run` vs `active_runs`
* **Settings and processes:**
  * `JOBHUNT_ALLOW_BROWSER`: is it a setting or read from `os.environ`?
  * the semaphore guards browser contexts, not pages
  * signal handlers can't be installed in the embedded runner thread
* **Compose:**
  * the `api` command drops `--workers 1`
  * `stop_grace_period` is listed twice
  * `mem_limit` vs `deploy.resources`
  * `memswap_limit` isn't set, so a container can use swap past its limit before an OOM kill
* **Other:**
  * Q1a's accepted risk vs "first seen stays visible"
  * `.env.example` is missing the new variables
  * "collected now" and "real disk figures" need dates and numbers

---

## What needs your decision vs text-only fixes

All three blockers and most majors have one obvious fix. Only two points involve a real choice:

1. **B3, how long a manual request may wait before it's dropped.** The suggestion is 10 minutes, then marked `failed`.
2. **P5-10, whether the laptop's Docker scheduler follows `JOBHUNT_SCHEDULER_ENABLED`.** The suggestion is yes, so the laptop doesn't scrape on its own unless you switch it on.

Everything else can be fixed by editing the text, with no new decisions.

---

## Resolution (2026-12-09, author: "Fix them now")

Defaults applied for the two open points: a waiting manual request expires after **10 minutes**, and the scheduler container **honours `JOBHUNT_SCHEDULER_ENABLED`**.

| Finding | Fix in the design |
|---|---|
| B1 manual resume loop | `submit_resume` files manual runs under lane `manual`; `launcher.start` drops its own lane checks; recovery retries next tick (item 32, 33, 34) |
| B2 wrong page | `Companies.tsx` owns the Starting… / Waiting / Cancel flow; `ScrapeRequestOut` added (item 37) |
| B3 stuck pending request | `POST /scrape/requests/{id}/cancel` + Cancel button; 10-min / 120-s expiry each tick (items 32, 37) |
| P5-1 … P5-10 | `BEGIN IMMEDIATE` via a fresh session; `params` table with manual concurrency capped at 2; `check_resumable`; tick order; slots; cancel watcher via `RunCancelled`; `ScrapeRequestRow`; broken tests listed; `/healthz` shape fixed in item 5; scheduler honours settings (items 31–40a) |
| O-1 … O-14 | logging (`logs.py`), storage tests, sweep/prune flags and cron command, `FeedItem` excludes `sort_date`, Caddy env and build context, `logging: local`, seed + `make docker-migrate`, bootstrap item 54a (incl. swap), `pull_backup.sh` paths, UTC cron times, verification rewritten, docs lists rebuilt, stale text above the plan corrected |
| Phase 6 nits | `next` validated, HMAC with `compare_digest` and `.` separator, no-token login, `RuntimeError` in lifespan, docs off in production, logout caveat |

Not re-reviewed: Stage 9's one re-audit was already used.
