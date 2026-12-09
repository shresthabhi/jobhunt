# Stage 9: Implementation Readiness Test (round 1)

* **Target:** [docs/designs/scraper-hetzner-readiness.md](docs/designs/scraper-hetzner-readiness.md), DetailedRange lines 726–1169. The document was not edited after Stages 5–8.
* **Context:** `concepts_brief.md`, `brainstorm_backlog.md`, and the codebase.
* **Reviewers** (all three completed):

  | Reviewer | Standard | Blockers | Majors | Nits |
  |---|---|---|---|---|
  | `egm-implementation-readiness` | `implementation-readiness-standard` | 4 | 22 | 9 |
  | `egm-codebase-details` | `implementation-readiness-standard` | 6 | 20 | 9 |
  | `egm-style` | (persona) | 0 | 13 | 13 |

* **Date:** 2026-12-08

**Verdict: NOT READY.** The plan can't be implemented as written. After removing duplicates, 7 blockers remain. Three of them repeat Stage 7 blockers or majors that were never fixed. The rest are concrete code facts the plan gets wrong or leaves out.

## Checks done by the review lead

| Claim | Result |
|---|---|
| `.env.example` already exists, so item 53 should modify it, not create it | **Confirmed.** It exists and sets `JOBHUNT_SCHEDULER_ENABLED=true` (line 9) |
| `record_fixture` can't serialise `CompanyRef` | **Confirmed.** It calls `ref.model_dump()` without `mode="json"` (`record_fixture.py:62`), and `known_ids` is a frozenset |
| Tests read the real `config.yaml` | **Confirmed.** `conftest.py` never sets `JOBHUNT_CONFIG_FILE` |
| Skip hints only load for Workday | **Confirmed.** `INCREMENTAL_ADAPTERS = {"workday"}` (`scrape.py:96`, used at `:127`) |
| `RunError` has no `kind` column | **Confirmed.** The only `kind` column is on `ScrapeRun` (`models.py:154`) |

---

## Blockers (deduplicated)

| ID | Item | Finding | Fix | Raised by |
|---|---|---|---|---|
| **R1** | 16, 18, 19 | **The listing-vs-stored comparison flags almost every known job as a mismatch.** For Workday, the stored URL is absolute while the listing has a relative `externalPath`; the stored location comes from the detail page; the stored title has been through `plain()`. A skipped row never refreshes these columns (`storage.py:179-198`), so it never improves. Result: today's working Workday skip regresses, and `run_errors` floods. | Store a listing signature, or per-adapter values derived from the listing, and compare those. Specify how stored NULLs are handled. | readiness B1, codebase B3 (Stage 7 B1) |
| **R2** | 47 | **The base + production Compose overlay still starts the `backend` service (with an embedded scheduler, port 8000 public) and the Vite `frontend` (port 5180).** Compose overlays can't remove services, and they merge `ports`. None of the five new services gets `config.yaml`, `env_file`, `JOBHUNT_DATA_DIR` or `JOBHUNT_CONFIG_FILE`. Caddy has no persistent `/data` volume, so TLS certificates are lost on every restart. | Use a standalone production Compose file, or rename the service and use `profiles` / `!reset`. List environment, env files and volumes for every service, plus Caddy's mount targets. | readiness B2, codebase B5 |
| **R3** | 33, 34, 47 | **The scheduler and runners would run in embedded mode in production.** Only `api` gets `JOBHUNT_CONTROL_URL=remote` and the tokens. So the `scheduler` container would launch scrape child processes inside its own 256 MB limit, and the runners have no internal token. | Give `scheduler` remote mode, both runner URLs and the token. Give both runners the token. Define what happens when the token is unset. | codebase B6 |
| **R4** | 51 | **`alert.sh` can't reach the API.** `http://localhost` doesn't match the `{$JOBHUNT_DOMAIN}` site, and Caddy answers HTTP with a 308 redirect that `-f` doesn't catch. jq isn't specified. | Request `https://$JOBHUNT_DOMAIN/api/healthz`, or add a localhost-only Caddy block. Name jq. Define what to do when a value is null. | readiness B3, codebase M20 (Stage 6 F10) |
| **R5** | 43, 44 | **Auth breaks the frontend.** The login check calls the open `/health`, so it accepts any token. CSV export (`Jobs.tsx:104`) and attachments (`JobDetail.tsx:123`) return 401. A 401 on `/login` causes a redirect loop, because `App.tsx` polls `/scrape` every 15 s on every route. | Use cookie auth (Stage 8 S6), or blob downloads plus a protected check endpoint plus a guard against the loop. | readiness B4, codebase M16/M17 (Stage 7 C3) |
| **R6** | 9, 13 | **Phase 2 fails the test suite.** Fixture replays rely on the real `config.yaml` (`countries: India`). With empty default settings, eightfold, oracle_hcm, phenom and successfactors send unfiltered requests that the fixtures don't hold. `test_successfactors_sitemap.py:38` patches the removed import. | Pass India settings in `_run()` and in `record_fixture.replay`, and add the test files that need changing. | codebase B1, readiness M3, codebase M5 |
| **R7** | 24 (and 17) | **The gate's second fixture recordings can't be made.** `record_fixture` already fails on the frozenset. It always overwrites `fixtures/<adapter>/` and records with empty settings. `RunError` has no `kind` column for `id_mismatch`. | Fix `record_fixture` (dump with `mode="json"` and an include list, add `--out day2/`, use real settings). Add a `run_errors.kind` column, or define an error-message prefix. | codebase B2/B4, readiness M10 |

---

## Majors (deduplicated, by phase)

### Phase 1
* **P1-a: the tick file has no writer until Phase 5.** `scheduler_tick_age_s` has no source in Phases 1–4.
  * **Fix:** touch the file in `api/scheduler.py` from Phase 1, or report null until Phase 5.
  * Raised by: readiness M1, codebase M18, style M3.
* **P1-b: the request and slow-SQL logs would be invisible.** The `jobhunt.*` loggers have no handler and no INFO level. It's also unspecified whether `JOBHUNT_SLOW_QUERY_MS` is a cached `Settings` field (which would break the "threshold 0" test).
  * **Fix:** specify the logging setup and how the threshold is read.
  * Raised by: readiness M2, codebase M18.
* **P1-c: unspecified values.** The plan doesn't define `disk_used_pct`, the database check query, `auth` before Phase 6, or what happens when the tick file is missing.
  * Raised by: readiness M1.

### Phase 2
* **P2-a: cooldown minutes have no path to where they're used.** `cooldowns.record` is called from `DomainLimiter`, not `scrape.py`.
  * **Fix:** give the signatures for `DomainLimiter` and `cooldowns.record`, and update the stub in `test_crawl_schedule.py:97`.
  * Raised by: readiness M4, codebase M6.
* **P2-b: reuse an existing parameter.** `PoliteClient` already takes `detail_ttl_seconds`; pass it instead of adding `detail_cache_hours`. `respect_robots_txt` is still read indirectly from the config file.
  * Raised by: codebase M7.
* **P2-c: `ScrapeSettings` is underspecified.** Defaults and caching aren't defined. `adapters/runner.company_ref` (used by `record_fixture`, `manual_import` and the planner) must attach the settings.
  * Raised by: readiness M5.

### Phase 3
* **P3-a: `known` would only reach Workday.** `INCREMENTAL_ADAPTERS` must change, or the hints must load whenever `skip_enabled` is true.
  * Raised by: readiness M6, codebase M1.
* **P3-b: Workday's skip turns off when Phase 3 ships** (the list ships empty).
  * Raised by: readiness M7 (Stage 6 F1, Stage 7 C5).
* **P3-c: the `SkipStats` plumbing is undefined.**
  * Not specified: where `SkipStats` lives (adapter attribute?), its fields, who creates `seen`, and the row keys.
  * Two files that write `company_runs` are missing from the plan: `checkpoint.record_company` and `run_history.rows_from_results`.
  * Raised by: readiness M8, codebase M2/M3.
* **P3-d: what a listing-only `normalize()` does is unspecified for each adapter.** For example, Workday's `source_id` comes from the detail page. Some adapters filter results after the detail fetch.
  * Raised by: readiness M9.
* **P3-e: fixture gaps.** darwinbox has no fixture, `custom_json` fixtures are split across two folders, and "first rollout" is never named.
  * Raised by: readiness M10, codebase M4, style M5/M6.
* **P3-f: item 22 names the wrong files.** The models are in `scrape_health.py`, not `schemas.py`. There's no per-run table. Frontend types are in `lib/api.ts`.
  * Raised by: codebase M8, readiness M11.

### Phase 4
* **P4-a: tests and code paths are missing.** `test_api.py:41,65,173,182` assert that `job.json` is listed and served. The close path still writes `job.json` (`storage.py:237-245`). `test_storage.py` needs rewriting, not just extending.
  * Raised by: readiness M12, codebase M9.
* **P4-b: sweep and prune parameters are open.** The defaults aren't stated (72 h?). The cache folder is `data/cache/http`. The prune tool has no flag that applies deletions.
  * Raised by: readiness M13, style M7.

### Phase 5
* **P5-a: the `starter`, `busy` and `resumer` signatures don't match today's `launcher` functions.** Recovery lives in `launcher.recover`, not in the scheduler.
  * Raised by: readiness M14.
* **P5-b: error codes drift.**
  * Today `NotResumable` returns 409 on resume and 404 on cancel (`test_checkpoint.py:155-156`). The runner maps it to 400, and the API passes through only 409 and 503.
  * Whether `busy` is a bool or a reason string is undefined.
  * Raised by: readiness M15, codebase M13/M14, style (Stage 6 F17).
* **P5-c: `GET /schedule` and `GET /scrape` can't be built.** `scheduler_enabled` is removed, `next_run()` is None in the API process, and `Companies.tsx:249` mentions the old setting.
  * Raised by: readiness M16, codebase M10.
* **P5-d: scrape children die with their container.** Every `deploy.sh up -d` kills runs in progress.
  * **Fix:** forward SIGTERM to the child processes, and set `stop_grace_period`.
  * Raised by: readiness M17, codebase M12, style M8 (Stage 5/6).
* **P5-e: two embedded schedulers would run.** `--workers 2` with the embedded default starts the tick twice, so a run could be resumed twice.
  * Raised by: readiness M18.
* **P5-f: `JOBHUNT_EMBEDDED_QUEUE` is undefined.** Laptop `.env` files with `JOBHUNT_SCHEDULER_ENABLED=true` would be silently ignored, because `Settings` uses `extra="ignore"`.
  * Raised by: readiness M19, codebase M11.
* **P5-g: the browser routing rule misses `next_click`.** Reuse `custom_json.load_config`.
  * Raised by: codebase M15 (Stage 7 B2).

### Phase 6
* **P6-a: an empty token counts as "set".** `.env.example` ships empty values, so auth is on with an empty token. Tests read the developer's real `.env`, so a developer with a token set would see every existing API test return 401.
  * **Fix:** treat an empty string as unset; pin the tokens in `conftest`.
  * Raised by: readiness M20.

### Phase 7
* **P7-a: the seed step is gone.** It's removed from container start-up, but no other step runs it.
  * **Fix:** add `run --rm api uv run python -m jobhunt.seed` to `deploy.sh`.
  * Raised by: readiness M21, codebase M19.
* **P7-b: there's no server bootstrap item.** Missing:
  * host packages: Docker, sqlite3, jq, Node, logrotate
  * repo path and `.env`
  * the initial data copy
  * installing the crontab
  * the host time zone vs "09:30 IST" (`CRON_TZ`)
  * absolute paths in scripts
  * Raised by: readiness M22, style N6.
* **P7-c: `.env.example` is marked "Create" but already exists** (confirmed).
  * Raised by: codebase M11.
* **P7-d: the rollback isn't specified.** The cancel and alert timings are unmeasurable or don't match the cron schedule.
  * Raised by: style M11/M12/M13.

### Text-level
* **T-a: the phase count.** It says seven; there are eight (0–7).
  * Raised by: style M1, readiness N9.
* **T-b: the `generic_browser` rule contradicts itself.**
  * Raised by: style M2, codebase N6.
* **T-c: gate test 2 is missing from item 23.**
  * Raised by: style M4 (Stage 6 F13).
* **T-d: `deploy.sh` fails open.** Abort when the tokens are empty, and alert when `auth` is false.
  * Raised by: style M10 (Stage 5 I5, Stage 7 C4).

## Nits (grouped)

* **Types and contracts:**
  * The frontend type is `Job`, not `JobSummary`.
  * `FeedItem` inherits `sort_date`, which is a feed contract change.
  * "Posted null" shows when both dates are null.
  * The migration's `down_revision` must be `e3a9c4b7d2f1`.
  * It's unclear which field is reported when several mismatch.
* **Test and document lists:** `test_storage.py` has no `known_ids`. Docs pages are missing for `checkpoint`, `run_history`, `record_fixture`, `runner`, `root-files`, `Companies` and `scrape_health`.
* **Config:**
  * `per_domain_delay_seconds` and `max_retries` in `config.yaml` are already never read.
  * Changing `config.yaml` to the IST window also changes the laptop's schedule.
  * Scrape health's day buckets follow `schedule.timezone`, so history days shift.
* **Scripts:**
  * `backup.sh` should only rotate the `jobhunt-*.db` glob.
  * `git pull` rewrites `deploy.sh` while bash is running it.
  * Item "40a" breaks the numbering.
  * The test count says 190; the codebase reviewer counted 110 `def test_` functions before parametrisation. 190 were collected by pytest, so the figure is right.
* **Style:**
  * second person ("you")
  * "Type / Scope" lines that add nothing
  * the "Drafted with EGM" signature
  * time-zone naming
  * "run in exec form"
  * the Caddy compression sentence

---

## Relationship to Stage 8

Stage 8's ranked list predicted where the plan would fail, and this stage confirms it:

| Stage 8 recommendation | Stage 9 blockers and majors it would remove or simplify |
|---|---|
| **S1:** move the skip into its own design | R1, R7, P3-a–P3-f (most of Phase 3 leaves this plan) |
| **S3:** use database coordination instead of the runner HTTP layer | R3, P5-a, P5-b, P5-c (partly), P5-e, and the token and 503 parts of P6-a |
| **S5:** defer Phase 2 and mount `config.yaml` | R6, P2-a–P2-c |
| **S6:** cookie auth | R5 |

Even if all of S1, S3, S5 and S6 are adopted, these still need fixing in the text:
* R2 (Compose)
* R4 (`alert.sh`)
* P1-a–P1-c (observability)
* P4 (storage tests and sweep parameters)
* P5-d (child lifecycle)
* P5-f (the scheduler setting)
* P5-g (browser routing)
* P7 (seed, bootstrap, `.env.example`, rollback)
* the text-level items
