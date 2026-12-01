# `backend/jobhunt/discover.py`

**Source:** [discover.py](../../../../backend/jobhunt/discover.py)
**In one sentence:** The phase-1 discovery command: visits each company's careers site in a headless browser, works out which job platform it uses and how to reach its jobs, and records the result in the `companies` table and a CSV report.

## What it does

Before jobs can be scraped, the project must know, for each of ~740 companies, which ATS (applicant tracking system: the software companies use to post jobs) runs its careers page, and the identifier ("board token") or API URL the matching adapter needs. Discovery finds this out from evidence, never by guessing from the company name.

```
uv run python -m jobhunt.discover [--company NAME] [--limit N] [--refresh]
                                  [--status FAILED] [--concurrency 6] [--report-only]
                                  [--input-csv FILE] [--only-selected]
```

**Per company** (`discover_company`):

1. In the background, check the hints from the input CSV (its API URL, or its platform + token) with [probes.py](discovery/probes.md).
2. Open the careers URL (or the website if there is no careers URL) in Chromium and visit up to 4 pages, choosing each next page by what was found:
   - if the start URL fails and is a bare domain (`acme.com`), retry `www.acme.com`;
   - if the careers URL is broken, blocked or robots-refused, fall back to the homepage;
   - if the best platform needs network capture and no API call was seen, follow a "View all jobs" link;
   - if the best platform has no token yet (or still needs its API call), follow the link/iframe to its hosted board;
   - if nothing was detected, no job JSON was seen and fewer than 3 job links exist, follow up to 2 careers-looking links.
3. Collect signals from all visited pages, rank platforms ([platforms.py](discovery/platforms.md)) and decide a status (`_decide`).
4. For Greenhouse, Lever, Ashby, Workable, SmartRecruiters and Workday, confirm the token with one API call; a failed probe turns `OK` into `FAILED` (or `BLOCKED` for robots refusal).
5. Save captured job-like network calls for adapter building and compare the result with the CSV (`correction`).

**Statuses** written to `companies.status`:

| Status | Meaning |
|---|---|
| `OK` | Platform and a usable token or JSON endpoint found. |
| `NEEDS_BROWSER` | Platform (or a list of 3+ job links) found, but no JSON endpoint captured; a browser-based adapter is needed. |
| `EXTERNAL_BOARD_ONLY` | No own job board; the site only links to external boards (LinkedIn, Naukri, ...). |
| `BLOCKED` | robots.txt forbids it, or a bot wall/captcha/login page was shown. |
| `NO_CAREERS_PAGE` | No URL in the input, or the homepage loaded but had no careers link. |
| `FAILED` | Pages did not load, a token failed its API check, a probeable platform had no token, discovery timed out or crashed, or the careers page loaded but showed no ATS, API or job links (error text starts `NO_JOB_LISTINGS`). |

**Batch run** (`run`): selects companies, skips those with a cached result younger than 7 days (unless `--refresh` or `--status`), runs up to `--concurrency` (default 6) companies at once with a 300 s timeout each, writes each result to `data/discovery/raw/<slug>.json`, and finally rebuilds the outputs from all cached results (`write_outputs`).

## Where it fits

- Run from the command line (and the Makefile). Not called by the API.
- Uses [discovery/browser.py](discovery/browser.md) (`visit`, link pickers), [discovery/platforms.py](discovery/platforms.md), [discovery/probes.py](discovery/probes.md), [discovery/jobjson.py](discovery/jobjson.md) (`_looks_like_job`), [crawl/polite.py](crawl/polite.md) (`PoliteClient`, `rate_key`).
- Reads the `companies` table (populated by [seed.py](seed.md)) and the input CSV (`settings.input_csv`, default `data/input/companies.csv`).
- Writes `companies` (discovery columns), `scrape_runs` (a `kind="discover"` row) and `run_errors` ([models.py](models.md)).
- Its `adapter_tag`, `board_token` and `api_endpoint` drive which adapter [scrape.py](scrape.md) uses ([adapters/registry.py](adapters/registry.md)).
- `_browser_ua` is reused by [tools/inspect_site.py](tools/inspect_site.md).

## Functions and classes

### Constants
- `MAX_PAGES = 4` pages per company; `COMPANY_TIMEOUT_S = 300`; `FRESH_SECONDS = 7 days` (cache freshness); `PROBEABLE` = the six platforms with public APIs.
- `CSV_COLUMNS`: columns of `discovery_results.csv`: company_name, detected_platform, board_token, api_endpoint, evidence, adapter_tag, status, error, checked_at, jobs_reported, start_url, final_url, csv_platform, csv_board_token, correction, csv_api_test, platform_probe, json_endpoints_found, external_boards, other_platform_signals.

### `_dirs() -> dict[str, Path]`
- Creates and returns `data/discovery/`, `data/discovery/raw/`, `data/discovery/network/` and `data/cache/pages/`.

### `_with_scheme(url) -> str | None`
- Adds `https://` if missing; `None` for empty.

### `_collect_signals(obs) -> list[Signal]`
- Runs `detect_signals` over the final URL (`navigated`), network requests (`network` for xhr/fetch/document, else `script`), iframes, links, forms, scripts and URLs found in HTML.

### `_ats_link(obs, platform) -> str | None`
- First iframe or link on the page that points at the given platform's hosted board.

### `async _csv_checks(client, c) -> ProbeResult | None`
- If the company has a CSV API endpoint, test it with the CSV's `http_method` and `request_body`. Else, if the CSV names a probeable platform and a token, probe it (except Workday, whose CSV tokens lack the host). Else `None`.

### `_CSV_ROWS`, `_load_csv_rows(extra=None)`
- Module-level dict `{company name: CSV row}` loaded from the configured input CSV and, if given, `--input-csv`.

### `async discover_company(browser, client, c) -> dict`
- The per-company procedure above. Opens a browser context with a Chrome-like user agent ending in the configured project user agent, 1366x900 viewport, `en-IN` locale, and a route filter that blocks images, media, fonts and any non-document request to forbidden boards.
- **Returns:** a result dict with all `CSV_COLUMNS` plus `slug` and `pages` (per-page details: URL, why it was visited, final URL, status, title, error/blocked/skipped, JSON hit count, up to 10 job-API calls, job link count).
- **Side effects:** browser and HTTP traffic; page HTML saved to `data/cache/pages/<slug>/pN.html`; writes or deletes `data/discovery/network/<slug>.json`.

### `CAREERS_PATH_HINT(obs) -> bool`
- True if the final URL path or title contains career/job/join/opening/hiring/vacanc/work. Used to decide that a careers page was actually reached.

### `_browser_ua(browser, ua_suffix="") -> str`
- `settings.browser_user_agent(browser.version)`: a Chrome user agent with the real version, followed by the configured user agent. The `ua_suffix` parameter is ignored.

### `_best_json_hit(visits)`
- Among captured JSON hits, prefer those whose sample item passes the strict job test, then larger reported totals, then more items.

### `_platform_api_call(visits, platform)`
- First captured jobs-API-looking XHR whose URL itself matches the platform.

### `_decide(result, c, visits, signals, csv_probe, found_careers_page) -> None`
- Fills `detected_platform`, `board_token`, `api_endpoint`, `evidence`, `adapter_tag`, `status`, `error`, `other_platform_signals` (next 5 candidates), `external_boards`, and sometimes `jobs_reported`. Order of decisions:
  1. A platform was detected:
     - probeable platform with token -> `OK` with the canonical endpoint; without token -> `FAILED`.
     - else a captured job JSON on that platform's host (or the platform needs network capture) -> `OK` with that JSON URL.
     - else a jobs-API XHR on the platform's host (body not captured) -> `OK` with that URL.
     - else `NEEDS_BROWSER`.
  2. No platform but a job JSON was captured -> `Custom (JSON API)`, `OK`.
  3. The CSV endpoint/probe worked -> that platform (or `Custom (JSON API)`), `OK`, noted "not seen on live site".
  4. 3 or more job-looking links -> `Custom (HTML)`, `NEEDS_BROWSER`.
  5. Only external boards -> `EXTERNAL_BOARD_ONLY`.
  6. robots refusal (when nothing loaded or the start URL was refused) or a bot wall -> `BLOCKED`.
  7. No URL -> `NO_CAREERS_PAGE`; nothing loaded -> `FAILED`; a followed careers link broke -> `FAILED`; no careers page found -> `NO_CAREERS_PAGE`; otherwise `FAILED` with `NO_JOB_LISTINGS: ...`.

### `_correction(c, r) -> str | None`
- Describes differences between the CSV and what was found live (`platform: CSV=X -> live=Y`, `token: CSV=a -> live=b`). Any `Custom (...)` result compares equal to CSV `Custom`.

### `_select(args) -> list[Company]`
- All companies by name, narrowed by `--input-csv` (names in that file), `--company` (case-insensitive substrings, repeatable), `--status` (status in the cached raw result), `--limit`.

### `async run(args) -> None`
- Batch driver described above. Shares one `PoliteClient` (6-hour cache TTL) and one Chromium. The browser is relaunched every 40 uses (Chromium leaks memory over hundreds of contexts) or if it disconnected; the old one is closed 310 s later so in-flight companies can finish. If a company fails with "browser has been closed", it is retried once on a fresh browser. Timeouts, browser errors and crashes become a `FAILED` result (`_error_result`), so no company is lost. `--report-only` skips visiting and only rebuilds outputs.

### `_error_result(c, error) -> dict`
- A `FAILED` result dict with the error, start URL and CSV hints.

### `async _safe_close(browser)`
- Close a browser, ignoring errors.

### `write_outputs(companies, trigger, scope, only_selected=False) -> None`
- **What it does:** reads every `data/discovery/raw/*.json`, and:
  - updates each company's discovery columns (`detected_platform`, `board_token`, `api_endpoint`, `evidence`, `adapter_tag`, `status`, `error`, `correction`, `checked_at`), or only the selected companies when `only_selected` (so statuses set by hand for others are kept);
  - creates a `scrape_runs` row (`kind="discover"`, status `done`) counting selected companies: `OK`/`NEEDS_BROWSER` as ok, anything else as failed with a `run_errors` row;
  - rewrites `data/discovery/discovery_results.csv` with one row per company that has a raw result (always all of them).

### `_parse_dt(v)`
- ISO string to datetime, or `None`.

### `main()`
- Parses arguments, logs to the console and `data/discovery/discovery.log`, quiets `httpx` logging, runs `run`.
- Flags: `--company` (repeatable substring), `--status` (repeatable; re-run only companies whose cached status matches), `--limit`, `--concurrency` (default 6), `--refresh` (ignore cache freshness), `--report-only`, `--input-csv` (implies `--only-selected`), `--only-selected`.

## Data in and out

- **Inputs:** `companies` table; input CSV (`company_name`, `http_method`, `request_body`; platform/token/endpoint columns are already on `companies` as `csv_platform`, `csv_board_token`, `csv_api_endpoint`).
- **Network:** each company's careers/home pages and what they load (via Playwright), robots.txt, platform API probes, CSV endpoints.
- **Files written:**
  - `data/discovery/raw/<slug>.json`: full per-company result (the cache).
  - `data/discovery/network/<slug>.json`: `{json_hits, job_api_calls}` captured for building adapters (deleted when nothing was captured).
  - `data/cache/pages/<slug>/p0.html`, `p1.html`, ...: page HTML.
  - `data/cache/http/...`: HTTP cache via the polite client.
  - `data/discovery/discovery_results.csv`, `data/discovery/discovery.log`.
- **DB:** `companies` (discovery columns), `scrape_runs`, `run_errors`.

## Gotchas and limits

- Cached results younger than 7 days are reused silently; use `--refresh` to force a new visit.
- `--status` both filters and forces a re-run of the matching companies.
- The input CSV must exist: `_load_csv_rows` opens `settings.input_csv` unconditionally.
- The "www variant" retry checks `"unreachable" in obs.skipped`, but `browser.visit` reports an unreachable host as `error`, not `skipped`; the retry still happens through the `obs.error` part of the same condition.
- Only 4 pages per company: deep or unusual careers sites may end as `NO_CAREERS_PAGE` or `NO_JOB_LISTINGS` even though jobs exist.
- LinkedIn, Naukri, Indeed and Glassdoor are never fetched (terms of service).
