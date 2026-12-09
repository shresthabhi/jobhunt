# Stage 6: Comprehension Test

* **Target:** [docs/designs/scraper-hetzner-readiness.md](docs/designs/scraper-hetzner-readiness.md). FeatureRange is lines 1–725; DetailedRange is lines 726–1169.
* **Reviewer:** `egm-comprehension`. It used no document standard, and read the document only: no codebase, no linked files.
* **Date:** 2026-12-08

## Paraphrase of FeatureRange

**The system today.** jobhunt scrapes about 738 company career sites into one SQLite database of about 62k jobs, and serves them through a FastAPI API and a React frontend. Today it runs only on a laptop.
* **Adapters.** Each adapter is a scraper for one job platform, such as Workday or generic_browser. It reads a listing page, then fetches each job's detail page.
* **Repeat fetches.** Only Workday skips detail pages for jobs it already has, and it decides by ID alone. The other adapters re-fetch every job once the 72-hour HTTP cache entry expires.
* **Scheduler and Chromium.** The scheduler runs inside the API process. It launches scrape subprocesses in two lanes (fast and slow) during a 09:00–18:00 New York window. Chromium runs inside those subprocesses with no memory limit.
* **Disk.** Disk use has no limit: about 5.5 GB of HTTP cache, 4.1 GB of per-job raw files, and 3 GB of old database backups.
* **Exposure.** Ports 8000 and 5180 are open with no authentication. Migrations run when a container starts.
* **Config.** Five adapters read `config.yaml` directly.
* **The baseline fix.** The Jobs page used to take 4–5 s to load. That was fixed with a generated `sort_date` column, three indexes, a lean list query and cached facets, and the design records it as its baseline.

**What the design proposes.** Run the scraper backend on one 4 GB / 40 GB Hetzner server without running out of memory or disk, and without exposing anything unauthenticated:
1. **Undated jobs.** Show `sort_date` (the posted date, or the first-seen day if there isn't one) as if it were the posted date. This is an accepted break from the project's "never guess" rule.
2. **Detail-fetch skip for all adapters.** Skip a detail page only when the listing's title, location and URL still match the stored row. Any mismatch is fetched again and logged as an `id_mismatch`. The skip is turned on per adapter or per company, and only after a four-test "ID gate" passes. generic_browser stays off.
3. **Disk limits.** A nightly sweep keeps `data/cache` under 1 GB. Per-job folders keep only the job-description PDFs.
4. **Five containers.**
   * Caddy: HTTPS and the static frontend.
   * The API: two uvicorn workers.
   * A scheduler process: tick, recovery and sweep only.
   * `fast-runner` (512 MB) and `slow-runner` (1 GB). Only `slow-runner` has Chromium, and it also runs every manual scrape. Each runner has an internal HTTP control API protected by a shared token.
5. **Admin auth.** A bearer token checked inside FastAPI, plus a separate token for the feed.
6. **Settings passed in.** A `ScrapeSettings` object is passed to adapters, instead of each adapter reading the config file.

**Other changes:**
* The scrape window moves to 00:00–09:00 IST.
* Backups are a nightly `sqlite3 .backup` that the laptop pulls.
* Alerts go to Telegram from a cron script that reads `/healthz`.

## Paraphrase of DetailedRange

The work is split into phases 0–7, one commit each:
* **Phase 0:** already done.
* **Phase 1:**
  * `sort_date` in the API schema, and the UI falls back to it for the date.
  * Request-timing middleware and a slow-SQL log.
  * A new `/healthz`.
* **Phase 2:**
  * A frozen `ScrapeSettings` dataclass, with environment-variable overrides.
  * `CompanyRef.settings`.
  * Five adapters and the crawl modules switched to taking settings as arguments.
  * A test that no adapter imports `load_user_config`.
* **Phase 3:**
  * A migration adding `company_runs.skipped_known` and `id_mismatches`.
  * `CompanyRef.known`, mapping each job ID to its stored title, location and URL, plus `skip_enabled`.
  * `detail_decision`, with tracking of IDs already seen and with normalisation.
  * Wiring into Workday and 13 other adapters.
  * `SkipStats` saved per company, and each mismatch written as a `RunError` row.
  * New columns on the scrape health UI.
  * The gate tests, and second fixture recordings.
  * `config.yaml` with an empty skip list.
* **Phase 4:**
  * Storage stops writing the raw per-job files, and the API serves attachments only.
  * A `cache_sweep` module and CLI, plus a one-off `prune_job_files` tool, with tests.
* **Phase 5:** a new `control/` package.
  * The launcher and scheduler move there. The scheduler is given `starter`, `busy` and `resumer` functions instead of calling them directly.
  * New `runner.py` (the control server), `scheduler_service.py`, and `client.py`. The client calls the runners over HTTP with httpx in production, and in-process in "embedded" mode.
  * The API's admin routes go through the client, returning 503 when a runner is unreachable.
  * The planner sends `render_list` html_cards companies to the slow lane.
  * A `Semaphore(2)` limits open browser pages.
  * The scrape window changes to IST, plus tests.
* **Phase 6:**
  * `require_admin` and `require_feed`.
  * A frontend login page and token handling, with tests.
* **Phase 7:**
  * Dockerfile `CMD` in exec form.
  * A production Compose override with five services, and a Caddyfile.
  * Scripts and config for deploy, backup, the laptop pull, alerts, cron and logrotate.
  * `.env.example` and new Makefile targets.

The plan ends with documentation updates and a verification plan: build, tests, lint, the per-adapter gate, a migration round trip, and seven one-time checks on the server.

---

## Findings

No section blocked the paraphrase. What limits understanding most is F6, the undefined lane, run and recovery model. The main internal contradictions are F1, F2, F3, F5 and F8.

### Checks done by the review lead

| Finding | Result |
|---|---|
| F9: attachments break once bearer auth is on | **Confirmed.** `frontend/src/pages/JobDetail.tsx:123` opens files with a plain `<a href="/api/jobs/{id}/files/...">`. A browser doesn't send an `Authorization` header on such a link, so attachments would return 401 |
| F12: dropping the URL query string defeats the URL check | **Confirmed in Stage 5** (I6). 26 company/URL-path groups in the database hold more than one job whose URLs differ only in the query string |
| F5: scrape children "keep going" across a container restart | **Confirmed wrong in Stage 5.** Stopping a container kills every process in it |

### Major

* **F1. Phase 3 makes Workday re-fetch every detail page.** (Items 18 and 21.)
  * Item 18 routes Workday through `detail_decision`, which returns `(True, "disabled")` when the skip is off.
  * Item 21 ships `skip_known_details: []`.
  * So on deploy, Workday loses today's skip and fetches every detail page again.
  * **Fix:** seed `[workday]` and run its gate in the same phase, or accept the regression explicitly and say for how long.
* **F2. The chosen design keeps the lane race that C2 was rejected for.** The API's `start_manual` and the scheduler's tick both check runner status separately. A tick can start a fast chunk between the API's `/status` check and its `/start` call.
  * **Fix:** add a guard: fast-runner refuses while a manual run is active in the database, or a lease row holds the slot. Otherwise accept the risk and soften C2's stated reason.
* **F3. The cache sweep contradicts itself.** Lines 393–397 say step 2 deletes the oldest files whatever their age, then that the sweep "only deletes files whose age is past their lifetime". The claim also assumes nothing is running at 09:30.
  * **Fix:** say that the size cap can delete files that haven't expired (it costs a re-fetch), or skip the cap step while a run is active.
* **F4. What happens at the end of the window isn't defined.** It isn't clear whether a run still going at 09:00 is stopped or keeps running, or what the 09:30 backup and sweep do if a run is still active. The longest run seen was 4.6 h.
  * **Fix:** state the rule.
* **F5. Runner restarts and out-of-memory kills aren't described correctly.**
  * Item 32 claims children survive a container restart. They don't.
  * CUJ 4 assumes the scrape process is the one killed. Inside a container, the kernel could kill Chromium or the runner's control server instead.
  * Deploying runs `compose up -d`, which recreates the runners mid-scrape. It also runs the migration while the old containers may still be writing.
  * **Fix:** describe the real lifecycle: children die with the container, the heartbeat goes stale after 180 s, and the run is resumed. Cover each out-of-memory case, and say whether to avoid deploying during the window.
* **F6. Core project terms are never defined:**
  * the scrape model:
    * lane, and what decides it: `SLOW_ADAPTERS` is never listed
    * chunk, run and company run
    * the three tables `scrape_runs`, `company_runs` and `run_errors`
    * heartbeat, recovery loop, orphans, checkpoint, resume and `auto_resume`
    * the scheduler's `queue` and `recovery` flags
  * code terms: `listing_only`, `CompanyRef`, `RawJob`, `normalize()`, `render_list`, html_cards vs generic_browser, `record_fixture`, `posted_date_raw`, `api_child_pid`
  * terms from other documents: "the brief", "fix 7", "fix 8a", "Ameriprise", "the 27 Nov backfill", "the feed contract"

  **Fix:** add a short "Current system" section or glossary.
* **F7. Manual scrapes aren't specified.** Every manual scrape runs on slow-runner and can include any companies, but the document never says what concurrency it uses, or whether it fits slow-runner's 1 GB.
  * **Fix:** state the concurrency, and show it fits the budget.
* **F8. The login check accepts any token.** It calls `/health`, which stays open.
  * **Fix:** check the token against a protected endpoint, or add `/auth/check`.
* **F9. Bearer auth breaks attachment links** (confirmed above).
  * **Fix:** fetch files through `api.ts` as blobs, or use signed or query-string tokens.
* **F10. `alert.sh` probably can't reach `/api/healthz`.** It calls `http://localhost/api/healthz`, but the Caddyfile defines only the domain's site block, and Caddy redirects plain HTTP to HTTPS on a domain site.
  * **Fix:** add a `localhost`/`:80` site block, or call the API container directly.
* **F11. "Turning the skip off is a config change with no deploy" doesn't hold up.**
  * `config.yaml` isn't mounted into the runner containers. Only `./data` is.
  * Settings are read once per scrape process, so a change only applies to the next run.
  * The environment variable overrides the file.
  * The per-company YAML files live in the source tree, so changing one needs a rebuild.
  * **Fix:** state where each setting lives on the server, and when a change takes effect.
* **F12. The URL check is weak when the job ID is in the query string** (confirmed above). It also isn't defined what happens when the stored field is NULL but the listing has a value.
  * **Fix:** keep the query parameters that identify the job, or treat a URL whose query was stripped as unverifiable. Define the rule for a NULL stored field.
* **F13. The gate can be bypassed.**
  * Gate test 2 isn't in item 23's test list.
  * Gate test 3 runs only "where two recordings exist", and only adapters in the first rollout get a second recording.
  * **Fix:** add test 2 to item 23, and make a second recording a prerequisite for turning the skip on.

### Nit

* **F14.** Goal 2 and CUJ 2 still mention "due for refresh". Change it to "`id_mismatch` re-fetches".
* **F15.** The `detail_decision` contract in the Technical Plan (line 353) doesn't match item 16. They differ in parameters (`seen`), return type, reasons (`unverifiable`, `disabled`, `id_mismatch:<field>`), and whether the fragment is stripped. Align them.
* **F16.** Line 369 says generic_browser may be turned on per company; the next line says never. Drop it from line 369.
* **F17.** Reply codes don't match:
  * The runner table says resume returns 202/409, but item 32 maps `NotResumable` to 400.
  * Q3 says "200/409", but the runner returns 202.

  Align them.
* **F18.** Goal 5 says the limits total "about 3 GB". The limits add up to about 2.37 GB. State the real sum, or say 3 GB includes the OS.
* **F19.**
  * "Seven phases": there are eight (0–7).
  * The NFR says each phase "can be deployed", but the server only exists after Phase 7. Say where Phases 1–6 are deployed.
* **F20.** The `ScrapeSettings` fields in §6 and item 8 differ (`respect_robots_txt`, and the environment overrides). Use one list.
* **F21.** The allowed values of `JOBHUNT_CONTROL_URL` aren't listed (`embedded` and `remote`). List them.
* **F22.** It's unclear whether the laptop runs the tick by default: line 441 says yes, while item 37 defaults `JOBHUNT_EMBEDDED_QUEUE` to false.
* **F23.** Fast-lane concurrency 8 appears only in item 31. Say it's unchanged from today and fits in 512 MB.
* **F24.** Verification step 3 says "scheduler reachable", but the scheduler has no server. Reword it around `scheduler_tick_age_s`.
* **F25.** Goal 6, Q5 and §5 each list different protected routes, and "export" is never mapped to a router. Use one canonical list.
* **F26.** Q1a overstates its risk. The list row still shows "· first seen …", so a matching date reveals that the date was inferred.
* **F27.** CUJ 5 calls the migration a "manual step", but `deploy.sh` runs it. Reword.
* **F28.**
  * The detail cache's change from 72 h to 24 h has no owner and no list of adapters.
  * Item 47's "minus the frontend service's production role" is vague.
  * The `/srv/frontend` mount isn't tied to the Compose file.
* **F29.** The Ameriprise paragraph isn't connected to the design. Add that the gate must be re-run after any change to an ID rule.

### Overlap with Stage 5

| Stage 6 | Same as Stage 5 |
|---|---|
| F3 | Z6, I8 |
| F5 | Inventive factual note (item 32) |
| F12 | I6 |
| F14 | Z5 |
| F7 | I7 (it's about the same manual-scrape routing) |
