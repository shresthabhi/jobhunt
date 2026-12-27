# `backend/tests/` — the test suite

**Source:** [backend/tests/](../../../../backend/tests/)
**In one sentence:** pytest tests that check adapters, storage, the API, scheduling and run recovery against a throwaway database and recorded web responses, with no network access.

## What it does

The tests prove two kinds of things. First, that each **adapter** (the code that reads one job
platform, such as Greenhouse or Workday) still turns a real site's responses into the same jobs.
Second, that the rest of the backend (storing jobs, the API, the scheduler, resumable runs, the
change feed, analytics) follows its rules: nothing guessed, nothing closed on a partial fetch, nothing
run twice. No test talks to a real website: recorded responses are replayed, or HTTP is mocked.

## How tests are isolated (`conftest.py`)

[conftest.py](../../../../backend/tests/conftest.py) is loaded by pytest before any test module.

- **Temporary database and data folder.** At import time it creates a fresh temp directory
  (`jobhunt-test-…` under the system temp folder) and sets two environment variables *before* any
  `jobhunt` module is imported: `JOBHUNT_DATABASE_URL=sqlite:///<tmp>/test.db` and
  `JOBHUNT_DATA_DIR=<tmp>/data`. Settings are read once and cached, so setting them first is what
  keeps tests away from the real `data/jobhunt.db` and `data/jobs/`.
- **`_migrated_db`** (session-wide, automatic): runs `alembic upgrade head` on that temp database once
  per test session, using `backend/alembic.ini` with the URL set explicitly. Tests therefore run
  against the real migration chain ([alembic/README.md](../alembic/README.md)), including the FTS5
  search index.
- **`no_run_history`** (opt-in fixture): records the highest `company_runs.id` before a test and
  deletes any rows added after it. Used by tests that run a scrape, because
  `test_scrape_health.py` expects to see only its own `company_runs` rows for today.
- **`FIXTURES`**: path to `tests/fixtures/`.

The database is shared by all tests in one session, not reset per test. Tests avoid collisions by
using their own company names (for example "ApiCo Testing", "StoreCo <timestamp>", "pl-*", "SH *"),
dates far in the future (`test_planner.py` uses 2031), and by setting any "running" run rows back
to "done". The temp directory is not deleted afterwards.

## Recorded-fixture approach for adapters

Each adapter is tested against real responses captured once from a real company site.

- **`tests/fixtures/<adapter>/`** holds, per adapter:
  - one `<key>.json` per HTTP request: the recorded `url`, `status_code`, `headers` and `text`. The
    key is the first 16 hex characters of a SHA-1 of method, URL, JSON body, `Accept` header and form
    data, so the same request always maps to the same file. Browser-rendered pages (Playwright) are
    stored the same way under a `RENDER` key.
  - `index.json`: key → `"GET https://…"`, a readable list of what was recorded.
  - `expected.json`: the `company` reference used (name, slug, platform, board token, API endpoint,
    careers URL…), `job_count`, and the full normalised `first_job`.
- **Recording:** `uv run python -m jobhunt.adapters.record_fixture <adapter> "<Company name>"` runs
  the adapter live (cache off) through `RecordingClient`, which saves every response and writes
  `expected.json`. After changing a parser, `… record_fixture <adapter> --replay` rebuilds
  `expected.json` from the saved responses. See `backend/jobhunt/crawl/recording.py` and
  `backend/jobhunt/adapters/record_fixture.py`.
- **Replaying:** `ReplayClient` answers requests from those files. A request that was never recorded
  gets an empty 404 and is added to `client.missed`; tests assert `missed` is empty, so an adapter that
  starts asking for new URLs fails loudly.
- **`tests/fixtures_extra/`** holds extra `custom_json` recordings for its other modes:
  `custom_json_embedded` (job data inside a Next.js page payload), `custom_json_angular` (Angular
  server state), `custom_json_detail` (one detail request per job). Same file layout.
  `record_fixture` only writes to `tests/fixtures/`; how these were placed here is not scripted.
- **`tests/fixtures/darwinbox_import/list_item.json`** is not an adapter fixture: it is one real
  Darwinbox list item used to build fake captures in `test_manual_import.py`.

Fixtures exist today for 28 adapters: ashby, custom_json, eightfold, freshteam, gem, generic_browser,
greenhouse, html_cards, html_table, jazzhr, keka, klimb, kula, lever, oracle_hcm, peoplestrong,
phenom, pyjamahr, recruiterbox, recruiterflow, ripplehire, smartrecruiters, successfactors, tech_mahindra
(real pages trimmed to one job), workable, workday, zoho_recruit, zwayam. An adapter may skip a fixture only if it declares an
`unverified_reason` (Darwinbox does: its API returns a Cloudflare block page).

## How to run

| What | Command |
|---|---|
| Everything (backend tests, then frontend type-check/build) | `make test` (repo root) |
| Backend tests only | `cd backend && uv run pytest` |
| One file | `cd backend && uv run pytest tests/test_api.py` |
| Tests matching a name | `cd backend && uv run pytest -k workday` |
| One adapter's fixture tests | `cd backend && uv run pytest tests/test_adapters.py -k greenhouse` |

pytest settings in `backend/pyproject.toml`: `testpaths = ["tests"]`, `addopts = "-q"` (quiet).
Dev dependencies: `pytest`, `respx` (mocks `httpx` HTTP calls), `ruff`.

## Test files

| File | What it covers |
|---|---|
| [conftest.py](../../../../backend/tests/conftest.py) | Temp DB and data dir, one-time migration, `no_run_history` cleanup (see above). |
| [test_adapters.py](../../../../backend/tests/test_adapters.py) | Every adapter has a fixture (unless it states `unverified_reason`); each fixture replays with no missed requests, `can_handle` accepts the company, job count and first job match `expected.json`; output sanity (unique non-empty ids, company name, title, source URL; salary numbers only with salary text, experience numbers only with experience text); the three `custom_json` extra modes (detail mode must yield HTML descriptions for over half the jobs and no "NA" descriptions); `html_cards` field-picking options; a few location and date parsing cases. |
| [test_api.py](../../../../backend/tests/test_api.py) | Search-text parsing (`"phrase"`, `-exclude`, `OR`, FTS syntax cannot leak); `GET /jobs`: active-only default, paging, full-text ranking and `⟦ ⟧` snippets, prefix matching, filters that treat "unknown" explicitly, experience filter keeping unstated jobs, `seen_after` and `run_id`, sort with unknowns last, `profile` (config.yaml filters); facets; job detail and file listing; files served as inert text with `Content-Security-Policy: sandbox` and no path escape; jobs are read-only (no PATCH, no tracking fields, no `/saved-searches`); CSV export; companies and runs; `POST /scrape` validation, 409 on overlap, stale "running" rows ignored; scheduler lanes (fast and slow may run side by side, manual run blocks both); scheduler config window and `GET /schedule`; `/analytics` scope, date range, and rejecting a reversed range. |
| [test_bot_check.py](../../../../backend/tests/test_bot_check.py) | Cloudflare bot checks: no retry, stop after four in a row, companies put off keep their status; the remembered Workday filter; host refusals and outages don't cause week-long waits; time limits double after timeouts. |
| [test_job_history.py](../../../../backend/tests/test_job_history.py) | Job history events, the first posting date kept through edits, what does and does not count as an edit, `/jobs/{id}/history`, stored hashes unaffected by the new field. |
| [test_own_site_sources.py](../../../../backend/tests/test_own_site_sources.py) | Companies moved from Workday to their own sites: adapter choice, requisition numbers kept as job ids, Accenture paging past its capped total and its exact posting date. |
| [test_checkpoint.py](../../../../backend/tests/test_checkpoint.py) | A run that crashes mid-way is marked failed with finished companies checkpointed; `--resume` redoes only unfinished companies and ends with correct totals and one `company_runs` row each; finished runs cannot be resumed; liveness uses the pid on this host and the heartbeat on other hosts; `launcher.recover` relaunches a dead recent run with its options and lane but leaves a 5-day-old one; `/runs/{id}/cancel` and `/resume` endpoints; `GET /feed/jobs` pages through changes by `(updated_at, id)` with no repeats, holds back rows changed in the last 60 seconds (`SETTLE_S`), returns nothing new for a caught-up cursor, and rejects a bad cursor (422). |
| [test_crawl_schedule.py](../../../../backend/tests/test_crawl_schedule.py) | Polite HTTP client: `Retry-After` as seconds or HTTP date; a 429 pauses the host and doubles its delay (capped); a 429 is retried after the pause; a huge `Retry-After` (an hour) is not waited for; stale cache entries are revalidated with `ETag` and a 304 reuses the body; detail pages use a longer cache TTL than listings. Batching: companies split into balanced, deterministic batches with Workday companies spread out; `"3/9"` parsing. Uses `respx` to mock HTTP. |
| [test_discovery_rules.py](../../../../backend/tests/test_discovery_rules.py) | Platform and board-token detection from URLs for 17 ATS URL shapes; Workday locale-only URL has no token; marketing domains are not detections; network evidence outranks a footer link; external boards (LinkedIn); the job-list JSON heuristic (accepts job lists, rejects blog/news/people-story/facet lists, special cases for WordPress job posts and MyNextHire); robots.txt longest-match rule; Eightfold on a custom domain; parsers never guess (ambiguous dates, unparseable locations, "Competitive" salary, "10 years of history"). |
| [test_health.py](../../../../backend/tests/test_health.py) | `GET /health` works on a freshly migrated DB; `seed_companies` loads a CSV (with a byte-order mark) and is idempotent on a second load. |
| [test_live.py](../../../../backend/tests/test_live.py) | Progress hooks do nothing outside a scrape; the live snapshot shows in-flight companies with request count, last HTTP status and back-off note, then final per-company results; a snapshot not updated for minutes is flagged `stale`; for older runs, progress is rebuilt from `scrape.log` lines matched to the run by time; `GET /scrape/live` returns the latest run and 404 for an unknown one. |
| [test_manual_import.py](../../../../backend/tests/test_manual_import.py) | Importing Darwinbox jobs from a HAR (browser network capture) or saved JSON: only the company's own host is used; base64 bodies decoded; detail responses fill descriptions and dates; source platform "Darwinbox (manual import)"; company status kept, note updated, run of kind `import` recorded; a later complete capture closes missing jobs; a partial capture (full page, or a page gap) closes nothing; saved JSON is never treated as complete; nothing usable is an error and records a failed run; non-Darwinbox companies are rejected. |
| [test_planner.py](../../../../backend/tests/test_planner.py) | Scheduler queue planning from run history: order (never scraped, then overdue, then fast, slow, last-failed), skip reasons (done today, back-off after repeated failures, BLOCKED retried weekly, host cooling down), fast/slow lanes; chunk filling within a time budget (always at least one); per-company timeout (floor, 3× usual, ceiling); host cooldowns expire and keep the later time; schedule window `contains` and `next_start`. |
| [test_scrape_health.py](../../../../backend/tests/test_scrape_health.py) | `GET /analytics/scrape` verdicts (healthy, regressed, recovered, flaky, still failing, new + `added` flag), 7-day history strip and streaks, `jobs_drop` and `slow` flags, daily transition counts and durations, nearest-rank percentiles, `full_runs_only`; `run_history.backfill` from a snapshot file (skips unknown companies and NO_ADAPTER, idempotent); `rows_from_results` skips unattempted companies and trims errors to 500 characters. |
| [test_storage.py](../../../../backend/tests/test_storage.py) | `persist_company`: first run inserts, dedupes, writes `job.json`, `description.html`, `raw_response.json` (no empty description files) and new-job events; second run counts new/updated/unchanged/closed, keeps `first_seen_at`, moves `updated_at` only for new, edited or closed jobs, marks closed in `job.json`, reactivates reappearing jobs; partial or collapsed results (5 of 20) never close jobs; safe, unique, length-limited folder names; listing-only results keep stored fields and files. |
| [test_successfactors_sitemap.py](../../../../backend/tests/test_successfactors_sitemap.py) | SAP SuccessFactors sitemap mode: the country code in a job URL slug (`IND`, `USA`, `PHL`…) is read, and jobs whose code names another country are skipped before fetching, with a note saying how many. |
| [test_workday_fallbacks.py](../../../../backend/tests/test_workday_fallbacks.py) | Workday: requisition id extraction from URLs; "Posted N Days Ago" parsing and the 7/30-day detail window after a first run; incremental runs skip details for known and old jobs; a rejected country filter (HTTP 422) falls back to unfiltered listing plus local location matching; a 429 on detail requests keeps the listing without details instead of failing. |

## Gotchas and limits

- Order matters a little: `test_scrape_health.py` counts today's `company_runs` and assumes other
  modules cleaned up theirs (`no_run_history`).
- Fixtures age: when a site changes, the replay still passes. Re-record to check an adapter against
  the live site.
- Some docstrings and comments still mention job tracking (for example `test_storage.py`'s module
  docstring "tracking fields preserved" and the `# detail, files, tracking` section header in
  `test_api.py`); the tests themselves now assert tracking is gone.
