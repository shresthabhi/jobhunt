# `backend/jobhunt/discovery/probes.py`

**Source:** [probes.py](../../../../../backend/jobhunt/discovery/probes.py)
**In one sentence:** Confirms a detected job-board token (or an API URL from the input CSV) really works by making one cheap request to the platform's public API.

## What it does

Discovery may see `boards.greenhouse.io/acme` on a page, but the token `acme` could be stale or wrong. A **probe** calls the platform's public jobs API once with that token and checks the answer is HTTP 200 JSON. It also reads how many jobs the API reports, which goes into the discovery report.

Two kinds of check:

- `probe_platform`: for platforms with a known public API (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Workday), build the canonical endpoint from the token and call it.
- `test_endpoint`: for an API URL written in the input CSV, call it exactly as written (method and JSON body from the CSV) and check the JSON contains a job-like list.

Every failure is turned into a `ProbeResult` with a readable reason; nothing is raised.

## Where it fits

- Called by [discover.py](../discover.md): `probe_platform` after a platform is detected, and both functions in `_csv_checks` for the CSV's own hints.
- Uses [crawl/polite.py](../crawl/polite.md) (`PoliteClient`, `RobotsDisallowed`), [platforms.py](platforms.md) (`canonical_api_endpoint`), [jobjson.py](jobjson.md) (`find_job_list`, `total_hint`).

## Functions and classes

### `class ProbeResult` (dataclass)
- `ok` (bool), `url` (what was called), `job_count` (as reported by the API, or `None`), `detail` (human-readable result), `robots_blocked` (true when robots.txt refused the URL).

### `WORKDAY_BODY`
- `{"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}`: the smallest valid Workday job search (one result), POSTed to the Workday endpoint.

### `async probe_platform(client, platform, token) -> ProbeResult | None`
- **What it does:** returns `None` if the platform has no canonical endpoint. Otherwise:
  - Workday: POST `WORKDAY_BODY`. SmartRecruiters: GET with `?limit=1`. Others: GET.
  - robots.txt refusal -> `ok=False, robots_blocked=True`. Any other exception -> `ok=False` with the exception text.
  - Non-200 -> `ok=False`, `"HTTP <code>"`; for Workday 422/500/502/503 it also checks for a maintenance page (below).
  - 200 but not JSON -> `ok=False`.
  - 200 JSON -> `ok=True` with the count: Greenhouse `len(jobs)`, Lever list length, Ashby/Workable `len(jobs)`, SmartRecruiters `totalFound`, Workday `total`.
- **Side effects:** network requests through the polite client (cached like any other request).

### `async _workday_maintenance_note(client, token) -> str`
- GETs `https://<host>/<site>` without cache. If the final URL contains "maintenance" or the first 5000 characters say "currently unavailable", returns a note saying the tenant shows a maintenance page; else an empty string. This avoids blaming the token when Workday is down for maintenance.

### `async test_endpoint(client, url, method, body) -> ProbeResult`
- **What it does:** calls a CSV-provided endpoint. `method` defaults to GET; for POST, `body` must be valid JSON (else `ok=False`, "CSV request_body is not valid JSON").
- Non-200, non-JSON, robots and other errors as above.
- With JSON: if `find_job_list` finds a job-like list, `ok=True` with `total_hint` or the list length as the count. An empty `jobs` list or an empty top-level list counts as OK with 0 jobs. Otherwise `ok=False`, "no job-like list found".

## Data in and out

- **Network:** the canonical platform endpoints listed under `canonical_api_endpoint` in [platforms.md](platforms.md), CSV endpoints, Workday board pages.
- **Files:** HTTP cache via the polite client.

## Gotchas and limits

- The JSON shape is not checked before reading counts: a Greenhouse/SmartRecruiters/Workday response that is valid JSON but a list (not an object) would raise `AttributeError` outside the `try` blocks, and the exception would reach the caller.
- The maintenance check builds `https://<host>/<site>`. For tokens from `myworkdaysite.com` URLs the real board path is `/recruiting/<tenant>/<site>`, so the check may not find the maintenance page there.
- Counts are what the API reports and may differ from what the adapter later stores (for example jobs outside the filters, or paging limits).
