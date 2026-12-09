# Goldfish Annotated Review Report

**Target:** `docs/designs/scraper-hetzner-readiness.md` (DetailedRange, lines 726–1169)
**Source:** [stage9-implementation-readiness-round1.md](stage9-implementation-readiness-round1.md), Stage 9 round 1. Related findings from Stages 7–8 are cross-referenced.

## How to read this report

Each finding has one category:
* **PROPOSE FIX:** the critique is valid, and an edit is given.
* **CONTEST:** the critique is wrong, with evidence.
* **DECLINE:** a nit that's recorded but not fixed.
* **ESCALATE:** the critique is wrong, but the evidence is outside what the reviewer could read.

**DECISION** marks a fix that depends on a structural choice only you can make. These are listed first. Each reopens a decision you made while drafting, and the fixes after them change shape depending on your answers.

### Decisions needed first

| # | Decision | Option A (keep current design) | Option B (Stage 8 recommendation) | Stage 9 items affected |
|---|---|---|---|---|
| **D1** | Detail-fetch skip | Keep Phase 3 in this design (R1 now fixed in place with raw list values), and fix R7 and P3-a–f | **Move Phase 3 to a follow-up design (S1).** Workday's current `known_ids` skip is left untouched. Phase 3 here shrinks to "no change" | R1, R7, P3-a…f |
| **D2** | How scrapes are controlled | Keep the two HTTP runners (Q3), and fix R3 and P5-a–c, P5-e in place | **Database coordination (S3).** Each worker runs its lane's tick locally; cancel is a database write; a manual start inserts a pending `scrape_runs` row inside `BEGIN IMMEDIATE`. That means four containers, no internal token, no client modes | R3, P5-a, P5-b, P5-c, P5-e |
| **D3** | Configuration boundaries | Keep Phase 2, and fix R6 and P2-a–c in place | **Defer Phase 2 (S5).** Mount `./config.yaml` read-only into every backend container, with the server copy as the source of truth | R6, P2-a…c |
| **D4** | Admin auth | Keep the bearer token in `localStorage` (Q5), and add blob downloads, a protected check endpoint and a guard against the login redirect loop | **HttpOnly session cookie (S6)** set by `POST /auth/login`. `require_admin` accepts the cookie; `/feed` keeps its bearer token | R5, P6-a (partly) |
| **D5** | API workers | Keep Goal 7 (2 workers) | **One worker (S4)** | P5-e (partly) |

The fixes below are written so they apply whichever way D1–D5 go. Where the wording differs by option, both variants are given.

## Author decisions, 2026-12-09 (applied to the design)

| Item | Decision | Status |
|---|---|---|
| Scheduler role | Keeps the schedule only; scrapes run in separate runner containers | Recorded |
| Separate database for coordination | Rejected (adds lag) | Recorded |
| D2: start/cancel mechanism | **Database polling** (author, 2026-12-09): `scrape_requests` table, runners poll every 1 s, cancel watcher every 2 s, no internal HTTP or token. Closes R3, P5-a, P5-b, P5-c, P5-e and the C2 race | Applied (§4, Phase 5 rewritten) |
| R2: Compose | Two standalone files with the same five services; laptop mirrors the server | Applied (item 47) |
| Domain | None yet: plain HTTP on port 80; HTTPS later by setting `JOBHUNT_DOMAIN` | Applied (items 47, 48) |
| R4: alerts | Deferred; `alert.sh` and Telegram removed | Applied (item 51 removed) |
| R5 / D4: login | Session cookie | Applied (Phase 6 rewritten) |
| R6 / D3: Phase 2 | Postponed; `config.yaml` mounted per environment | Applied (Phase 2 emptied, §6 rewritten) |
| R1: list-entry comparison | Three raw list values | Applied (§2, items 14–19) |
| D1: detail skip | **Own design** (author, 2026-12-09): `docs/designs/detail-fetch-skip.md`. R1 (fixed there), R7 and P3-a…f move with it | Applied |
| D5: API workers | **One worker** (author, 2026-12-09); two later when the portal brings users | Applied (Goal 7, item 46, memory budget, C5) |

---

## Prioritized Findings & AI Suggestions

### [Issue 1] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Blocker (R1)
* **Affected scope:** items 16, 18, 19 (Phase 3).
* **Discrepancy:**
  * `known` compares listing values with stored values taken from the detail page. For Workday, the stored URL is absolute while the listing has a relative `externalPath`, and the stored location comes from the detail page.
  * Skipped rows never refresh these columns (`storage.py:179-198`).
* **Rationale:** today's working Workday skip would regress, and `run_errors` would flood with false mismatches.
* ***AI Suggestion:*** PROPOSE FIX (**DECISION D1**)
* ***Justification:*** confirmed in code (`workday.py:374-376, 395-397`; `base.py:442`).
* ***Proposed edit (revised 2026-12-09: three raw list values instead of a hash, at the author's request; APPLIED to the design):***
  * **Rule:** compare tonight's list entry with the **stored list entry**, never with detail-page values.
  * New nullable columns `jobs.listing_title`, `jobs.listing_location`, `jobs.listing_url`, holding the list entry exactly as received (stable fields only). Written on every save, including listing-only saves.
  * `detail_decision` compares after `strip()` only. A known job with all three columns NULL returns `no_listing_record` and is fetched once; the save fills the columns.
  * New gate test 5: a second pass over the same fixture must return SKIP for every job.
  * Workday keeps today's ID-only skip until it passes the gate, so there is no regression.
  * First-run refill (measured 2026-12-09): about 18,200 pages for the first five adapters, about 21,800 with the next five, about 29,200 if `custom_json` and Workday join. About the same as one normal 72-hour cache cycle; the largest single company (5,181 pages) takes about 1.5 hours.
  * **If D1 = B** (skip moves to its own design): the same rule goes into that design instead, and Phase 3 here becomes "no change".

### [Issue 2] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Blocker (R2)
* **Affected scope:** item 47.
* **Discrepancy:**
  * An override file can't remove the base file's `backend` (port 8000) or `frontend` (port 5180) services. Compose merges `ports`.
  * The new services get no `config.yaml`, `env_file` or path environment variables.
  * Caddy has no `/data` volume.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:** replace item 47 with:
  * "`docker-compose.prod.yml` (Create, standalone; deploy with `-f docker-compose.prod.yml` only)."
  * List every service explicitly. Each backend service gets:
    * `image: jobhunt-backend` (built once)
    * `env_file: .env`
    * `JOBHUNT_DATABASE_URL=sqlite:////app/data/jobhunt.db`
    * `JOBHUNT_DATA_DIR=/app/data`
    * `JOBHUNT_CONFIG_FILE=/app/config.yaml`
    * `JOBHUNT_INPUT_CSV`
    * volumes `./data:/app/data` and `./config.yaml:/app/config.yaml:ro`
  * Caddy mounts `./deploy/Caddyfile:/etc/caddy/Caddyfile:ro`, `./frontend/dist:/srv/frontend:ro`, and a named volume `caddy_data:/data`.
  * "`docker-compose.yml` is unchanged; it stays the laptop setup."
  * The service list (api / scheduler / runners, or api / fast-worker / slow-worker) follows D2.

### [Issue 3] [`egm-codebase-details`] Severity: Blocker (R3)
* **Affected scope:** items 33, 34, 37, 47.
* **Discrepancy:** only `api` is told to use the remote runners. The scheduler would run in embedded mode and launch scrapes inside its own 256 MB limit. The runners have no token.
* ***AI Suggestion:*** PROPOSE FIX (**DECISION D2**)
* ***Proposed edit:***
  * **If D2 = B:** the finding no longer applies. There's no client mode and no token; each worker's service runs `python -m jobhunt.control.worker --lane fast|slow`.
  * **If D2 = A:**
    * In item 47, give `scheduler` `JOBHUNT_CONTROL_URL=remote`, both runner URLs and `JOBHUNT_INTERNAL_TOKEN`, and give both runners `JOBHUNT_INTERNAL_TOKEN`.
    * In item 32, add: "if `JOBHUNT_INTERNAL_TOKEN` is empty, the runner refuses to start (exit 1 with a clear message)."

### [Issue 4] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Blocker (R4)
* **Affected scope:** items 48, 51.
* **Discrepancy:** `curl http://localhost/api/healthz` doesn't match the domain site, and Caddy's 308 redirect isn't caught by `-f`. jq isn't named, and null values aren't handled.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:***
  * In item 48, add a second site block: `http://localhost:8080 { bind 127.0.0.1; handle_path /api/* { reverse_proxy api:8000 } }`, and publish `127.0.0.1:8080:8080` on caddy (localhost only).
  * In item 51:
    * Use `curl -fsS --max-time 10 http://127.0.0.1:8080/api/healthz | jq …`.
    * Name `jq` as a host package.
    * Alert when curl fails, when `disk_used_pct > 80`, when `scheduler_tick_age_s` is null or over 300, when either runner is unreachable, when `backup_pull_age_h` is null or over 72, or when `auth == false`.

### [Issue 5] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Blocker (R5)
* **Affected scope:** items 41–45.
* **Discrepancy:**
  * The login check calls the open `/health`, so it accepts any token.
  * CSV export (`Jobs.tsx:104`) and attachments (`JobDetail.tsx:123`) are plain links that would return 401.
  * A 401 on `/login` redirects in a loop (`App.tsx` polls `/scrape`).
* ***AI Suggestion:*** PROPOSE FIX (**DECISION D4**)
* ***Proposed edit:***
  * **If D4 = B (cookie):**
    * Item 41 becomes `POST /auth/login {token}`: constant-time compare, then set cookie `jobhunt_session` (HttpOnly, Secure, SameSite=Strict, Path=/, 30 days, value = HMAC of the token). Add `POST /auth/logout`. `require_admin` accepts the cookie.
    * Item 43: `lib/api.ts` adds no header. On 401 it redirects to `/login` unless the current path is already `/login`.
    * Item 44: Login posts to `/auth/login`, then checks `GET /auth/check` (protected).
    * Links keep working unchanged.
  * **If D4 = A (bearer):**
    * Add `GET /auth/check` (protected), and have the login page call it.
    * Add `frontend/src/pages/Jobs.tsx` and `JobDetail.tsx` (Modify): replace the two `<a href>` with a `download(path, filename)` helper in `lib/api.ts` (fetch with the header, then `URL.createObjectURL`).
    * Item 43: skip the redirect when the path is `/login`, and don't render the polling header on `/login`.

### [Issue 6] [`egm-codebase-details`, `egm-implementation-readiness`] Severity: Blocker (R6)
* **Affected scope:** items 9, 13.
* **Discrepancy:** fixture replays depend on the real `config.yaml` setting `countries: India`. An empty default `ScrapeSettings` breaks the eightfold, oracle_hcm, phenom and successfactors replays. `test_successfactors_sitemap.py:38` patches the removed import.
* ***AI Suggestion:*** PROPOSE FIX (**DECISION D3**)
* ***Proposed edit:***
  * **If D3 = B:** Phase 2 is removed. Item 47 mounts `config.yaml`, and Future Improvements lists "pass settings to adapters".
  * **If D3 = A:**
    * Item 13 adds `backend/tests/test_successfactors_sitemap.py` (Modify).
    * `tests/test_adapters.py::_run` and `record_fixture.replay` pass `settings=ScrapeSettings(countries=("India",))`.
    * Item 9 adds: "`adapters/runner.company_ref()` attaches `scrape_settings()`."

### [Issue 7] [`egm-codebase-details`] Severity: Blocker (R7)
* **Affected scope:** items 17, 24.
* **Discrepancy:**
  * `record_fixture` already fails (`model_dump()` with a frozenset field), overwrites fixtures in place, and records with empty settings.
  * `RunError` has no `kind` column.
* ***AI Suggestion:*** PROPOSE FIX (**DECISION D1**)
* ***Proposed edit:***
  * **If D1 = B:** moves to the skip design. Add one line there: "fix `record_fixture` serialisation first."
  * **If D1 = A:**
    * Add `backend/jobhunt/adapters/record_fixture.py` (Modify): `model_dump(mode="json", include={"name","slug","platform","board_token","api_endpoint","careers_url"})`, a `--out DIR` option (default `fixtures/<adapter>/`; second recordings go in `fixtures/<adapter>/day2/`), and `settings=scrape_settings()`.
    * Item 17 writes mismatches as `RunError(error="id_mismatch: <job_id>", url=<listing url>)`. No new column; scrape health filters on the prefix.

### [Issue 8] [`egm-implementation-readiness`, `egm-codebase-details`, `egm-style`] Severity: Major (P1-a)
* **Affected scope:** item 5.
* **Discrepancy:** `data/scheduler.tick` has no writer until Phase 5.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:*** add to Phase 1: "`backend/jobhunt/api/scheduler.py` (Modify): `_make_tick`'s `tick()` touches `get_settings().data_dir / 'scheduler.tick'` at the start of every run." In item 5: "`scheduler_tick_age_s` is null when the file is missing."

### [Issue 9] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Major (P1-b, P1-c)
* **Affected scope:** items 5, 6.
* **Discrepancy:** the `jobhunt.*` loggers have no handler. The slow-query threshold source is unspecified. The `/healthz` fields are underspecified.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:***
  * Item 5 adds: "`main.py` calls `logging.basicConfig(level=INFO, format='%(asctime)s %(name)s %(message)s')` at import (stdout, collected by Docker)."
  * "The slow-query threshold is read from `os.environ.get('JOBHUNT_SLOW_QUERY_MS', '200')` on each query, so tests can set it with monkeypatch."
  * `/healthz` fields:
    * `db`: `SELECT 1`
    * `disk_used_pct`: `shutil.disk_usage(data_dir)`
    * `auth`: `false` before Phase 6

### [Issue 10] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Major (P2-a, P2-b, P2-c)
* **Affected scope:** items 8, 11, 12.
* **Discrepancy:** cooldown minutes have no path to where they're used; `detail_ttl_seconds` already exists; the settings defaults are undefined.
* ***AI Suggestion:*** PROPOSE FIX (**DECISION D3**: void if D3 = B)
* ***Proposed edit (D3 = A):***
  * Item 11:
    * Reuse `PoliteClient(detail_ttl_seconds=...)`.
    * Add `DomainLimiter(cooldown_minutes: float)`, which passes it to `cooldowns.record(url, pause_s, minutes)`.
    * `PoliteClient(respect_robots: bool)`.
    * Update the `test_crawl_schedule.py:97` stub.
  * Item 8 lists defaults (`countries=()`, `workday_detail_days=None`, `skip_known_details=frozenset()`, `detail_cache_hours=72`, `host_cooldown_minutes=30`, `respect_robots_txt=False`) and says `scrape_settings()` is not cached.

### [Issue 11] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Major (P3-a … P3-f)
* **Affected scope:** items 16–23.
* **Discrepancy:**
  * `INCREMENTAL_ADAPTERS = {"workday"}` limits `known` to Workday.
  * Workday's skip turns off on deploy.
  * The `SkipStats` plumbing is undefined, and `checkpoint.py` / `run_history.py` are missing.
  * The listing-only `normalize` path is unspecified.
  * Fixture gaps (darwinbox, split custom_json folders, unnamed first rollout).
  * Item 22 names the wrong files.
* ***AI Suggestion:*** PROPOSE FIX (**DECISION D1**: void if D1 = B)
* ***Proposed edit (D1 = A):***
  * Item 17:
    * Replace `INCREMENTAL_ADAPTERS` with "load hints when the adapter is workday or `skip_enabled`".
    * Seed `config.yaml` with `skip_known_details: [workday]` in the same phase, after Workday passes the gate.
  * Item 16:
    * `adapter.skip_stats = SkipStats(skipped=0, mismatches=[], dups=[])`, created in `fetch_jobs`.
    * `detail_decision(..., stats, seen)`.
    * `run_company` reads it into its result dict as `skipped_known` / `id_mismatches`.
  * Add `run_history.py` and `checkpoint.py` (Modify) to write the two columns and the `RunError` rows.
  * Item 19: each adapter states its listing-only `normalize` path, and a test asserts the job is kept.
  * Darwinbox is excluded (no fixture; the skip stays off).
  * Name the first rollout: `smartrecruiters`, `eightfold`, `oracle_hcm`, `successfactors`, `phenom`.
  * Item 22 names `scrape_health.py` models `CompanyHealth.latest_skipped_known` / `latest_id_mismatches` and `Day.skipped_known` / `id_mismatches`, plus `frontend/src/lib/api.ts`.

### [Issue 12] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Major (P4-a, P4-b)
* **Affected scope:** items 26–30.
* **Discrepancy:**
  * Missing tests: `test_api.py:41,65,173,182` assert `job.json`.
  * The close path writes `job.json` (`storage.py:237-245`).
  * The sweep and prune parameters aren't stated.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:***
  * Item 26 adds: "remove the close-branch `job.json` update (`storage.py:237-245`); `files_dir` is set when `row.attachments` is non-empty and cleared otherwise."
  * Item 30 adds `backend/tests/test_api.py` (Modify): the file-listing tests use an `attachments/x.pdf` fixture. `test_storage.py` is rewritten to assert that no per-job files are written.
  * Item 28: default `--max-age-hours 72`, `--cap-gb 1`, cache dir `data/cache/http`; it runs from host cron at 09:45 Asia/Kolkata (after the backup).
  * Item 29: flags `--dry-run` (default) and `--apply`; `--apply` also sets `files_dir = NULL` for jobs without attachments.

### [Issue 13] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Major (P5-a, P5-b, P5-c, P5-e)
* **Affected scope:** items 31–37.
* **Discrepancy:**
  * The callable signatures don't match the existing `launcher` functions.
  * Error codes drift: `NotResumable` returns 409 on resume and 404 on cancel today.
  * `/schedule` and `/scrape` can't be built in remote mode.
  * Two embedded schedulers would run with `--workers 2`.
* ***AI Suggestion:*** PROPOSE FIX (**DECISIONS D2, D5**)
* ***Proposed edit:***
  * **If D2 = B:** largely void. Specify that each worker's tick calls `launcher.start` / `launcher.recover` in-process as today. The API's `/scrape` reads `active_run` from the database. `/schedule` reads `config.yaml` plus a `scheduler.tick` file per lane.
  * **If D2 = A:**
    * Callables: `starter(session, **launcher_kwargs) -> (pid, started)`, `busy(session, lane) -> str | None`, `resumer(session, run) -> pid`. `launcher.recover(session, resumer=launcher.resume)`.
    * Keep 409 for `NotResumable` on resume and 404 on cancel. `/status.busy` returns `lane_busy`'s reason string or null.
    * `ScheduleOut.enabled = True` in remote mode, and `next_run_at` comes from the scheduler's tick file.
  * **Either way:** the Dockerfile runs `--workers 1` (D5 = B), or item 36 refuses to start the embedded tick when `WEB_CONCURRENCY > 1` (D5 = A).

### [Issue 14] [`egm-implementation-readiness`, `egm-codebase-details`, `egm-style`] Severity: Major (P5-d)
* **Affected scope:** items 32 and 49; Technical Plan §4.
* **Discrepancy:** child processes don't survive a container stop, and every `up -d` kills runs in progress.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:***
  * Replace the item 32 sentence with: "On SIGTERM the runner/worker sends SIGTERM to each child process group (`os.killpg`). `scrape.py` marks its run `interrupted` and exits."
  * In item 47: `stop_grace_period: 60s` on runners/workers.
  * In item 49: "deploy outside 00:00–09:00 Asia/Kolkata; the script refuses to run inside the window unless `--force` is given. Interrupted runs resume through `mark_orphans` (heartbeat stale after 180 s)."

### [Issue 15] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Major (P5-f, P7-c)
* **Affected scope:** items 37, 53.
* **Discrepancy:**
  * `JOBHUNT_EMBEDDED_QUEUE` is undefined.
  * `.env.example` already exists with `JOBHUNT_SCHEDULER_ENABLED=true` (confirmed).
  * Existing `.env` files would be silently ignored.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:***
  * Item 37: **keep the existing `scheduler_enabled` setting** (Stage 5 Z8) as the embedded-queue switch. Don't add `JOBHUNT_EMBEDDED_QUEUE`.
  * Item 53 changes from Create to **Modify `.env.example`**: add the new token variables, and keep `JOBHUNT_SCHEDULER_ENABLED`.

### [Issue 16] [`egm-codebase-details`] Severity: Major (P5-g)
* **Affected scope:** item 38.
* **Discrepancy:** `html_cards` also launches Chromium through `paging.next_click`.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:***
  * Item 38 adds a `uses_browser(company) -> bool` function in `adapters/registry.py`. It returns true for `generic_browser`, or for `html_cards` when `custom_json.load_config(slug, "cards")` has `render_list: true` or `paging.next_click`. The planner sends those companies to the slow lane.
  * Add to item 39: "`_get_browser` raises `AdapterError('browser not allowed in this runner')` when `JOBHUNT_ALLOW_BROWSER=0`, which is set on the fast runner/worker."
  * Correct the count to "54 `generic_browser` + 5 `render_list` + 4 `next_click` `html_cards`".

### [Issue 17] [`egm-implementation-readiness`] Severity: Major (P6-a)
* **Affected scope:** items 41, 42, 45, 53.
* **Discrepancy:** an empty token counts as set, and tests read the developer's real `.env`.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:***
  * Item 42: "a validator turns empty strings into None for `admin_token`, `feed_token` and `internal_token`."
  * Item 45 adds: "`backend/tests/conftest.py` (Modify) sets `JOBHUNT_ADMIN_TOKEN=''`, `JOBHUNT_FEED_TOKEN=''` and `JOBHUNT_CONTROL_URL=embedded` (if D2 = A) before importing the app; auth tests set tokens with monkeypatch and `get_settings.cache_clear()`."
  * Item 49: "`deploy.sh` aborts if `JOBHUNT_ADMIN_TOKEN` or `JOBHUNT_FEED_TOKEN` is empty in `.env`."

### [Issue 18] [`egm-implementation-readiness`, `egm-codebase-details`] Severity: Major (P7-a)
* **Affected scope:** items 46, 49.
* **Discrepancy:** the seed step is removed from start-up, with no replacement.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:*** add to item 49, after the migration: `docker compose -f docker-compose.prod.yml run --rm api uv run python -m jobhunt.seed`. The local `docker-compose.yml` keeps its current `CMD` through a `command:` override.

### [Issue 19] [`egm-implementation-readiness`, `egm-style`] Severity: Major (P7-b)
* **Affected scope:** Phase 7.
* **Discrepancy:** there's no item for setting up the server.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:*** add item "**`deploy/bootstrap.md` (Create)**: a one-time setup checklist:
  1. Install Docker, the compose plugin, `sqlite3`, `jq` and `logrotate`. Node isn't needed if the frontend is built in Docker; see Issue 21.
  2. Clone to `/opt/jobhunt`.
  3. Create `.env` from `.env.example`.
  4. `mkdir data/backup`.
  5. Copy `data/jobhunt.db` (via `sqlite3 .backup`) and `data/jobs/**/attachments/` from the laptop.
  6. `crontab deploy/crontab`, with `CRON_TZ=Asia/Kolkata` at the top.
  7. Symlink `deploy/logrotate.conf` into `/etc/logrotate.d/jobhunt`.
  8. Add the laptop's SSH key."

  All script paths are absolute under `/opt/jobhunt`.

### [Issue 20] [`egm-style`] Severity: Major (P7-d)
* **Affected scope:** item 49; verification steps 6–7.
* **Discrepancy:** the rollback isn't specified, and the timings can't be measured.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:***
  * Item 49's rollback comment: "on the current commit, `alembic downgrade -1` if needed; then `git checkout <previous sha>`; rebuild; `up -d`. Restore `pre-deploy.db` only if the downgrade fails, accepting the loss of writes since the backup."
  * Verification step 6: "the child process exits within 60 s."
  * Verification step 7: "Telegram alert within 20 minutes."

### [Issue 21] [`egm-implementation-readiness`, Stage 8] Severity: Major (frontend build on the host)
* **Affected scope:** item 49 step 2.
* **Discrepancy:** Node is required on the 4 GB host.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:*** add `deploy/Dockerfile.caddy` (Create): a two-stage build (`node:22-slim` runs `npm ci && npm run build`, then a `caddy:2` stage copies `dist` to `/srv/frontend`). Item 49 drops `npm`. Item 47's caddy service builds from this file.

### [Issue 22] [`egm-style`, `egm-implementation-readiness`] Severity: Major (T-a … T-d)
* **Affected scope:** lines 728, 847, 879–881, 1023.
* **Discrepancy:**
  * The phase count says seven; there are eight.
  * The `generic_browser` rule contradicts itself.
  * Gate test 2 is missing.
  * Auth fails open with no check in deploy.
* ***AI Suggestion:*** PROPOSE FIX
* ***Proposed edit:***
  * Line 728: "eight phases (0–7); Phase 0 is done; each later phase leaves the laptop setup working and passes the full test suite."
  * Line 847: "`html_cards` can be turned on only per company; `generic_browser` is always off (enforced in `detail_decision`)."
  * Item 23: add gate test 2 (unit test of the `listing_dup` branch, plus an assertion of unique fixture IDs).
  * Fail-open: covered by Issue 17.

### [Issue 23] [all] Severity: Nit
| Nit | Suggestion |
|---|---|
| The frontend type is `Job`, not `JobSummary` | PROPOSE FIX |
| `FeedItem` inherits `sort_date`, which changes the feed contract | PROPOSE FIX: note it in item 55 (`docs/integration.md`) |
| "Posted null" when both dates are null | PROPOSE FIX: render "Date not stated" when both are null |
| The migration needs `down_revision = "e3a9c4b7d2f1"` | PROPOSE FIX |
| `backup.sh` rotation glob | PROPOSE FIX: rotate only `jobhunt-*.db` |
| `git pull` rewrites `deploy.sh` while it runs | PROPOSE FIX: the script ends with `exec` after a separate pull, or you run `git pull` before the script |
| Missing docs pages (`checkpoint`, `run_history`, `record_fixture`, `runner`, `root-files`, `Companies`, `scrape_health`) | PROPOSE FIX: add to item 56 |
| The IST window in a shared `config.yaml` changes the laptop's schedule | PROPOSE FIX: note it in item 40; the laptop keeps its own `config.yaml` (with D3 = B) |
| Item "40a" numbering | PROPOSE FIX: renumber |
| Second person ("you") | PROPOSE FIX |
| The 190-test count | **CONTEST:** pytest collected 190 tests on 2026-12-08 (`uv run pytest --co`). The reviewer counted 110 `def test_` functions, which ignores parametrisation |
| `config.yaml` `per_domain_delay_seconds`/`max_retries` are never read | DECLINE: pre-existing, out of scope |
| "Type / Scope" lines repeat the file path | DECLINE: required by the design template |
| The "*Drafted with EGM*" signature | DECLINE: required by the template's provenance |
| Wording ("run in exec form", the Caddy compression sentence, time-zone naming) | PROPOSE FIX |

---

## Counts

| Category | Count |
|---|---|
| PROPOSE FIX | 22 issues, plus 11 nits |
| …of which need a decision first (D1–D5) | 9 |
| CONTEST | 1 (test count) |
| ESCALATE | 0 |
| DECLINE | 3 nits |
