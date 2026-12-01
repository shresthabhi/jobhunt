# `backend/jobhunt/adapters/record_fixture.py`

**Source:** [record_fixture.py](../../../../../backend/jobhunt/adapters/record_fixture.py)
**In one sentence:** A developer command that runs one adapter against one real company and saves every HTTP response as a test fixture, so adapter tests can later run offline.

## What it does

Adapter tests should not depend on live websites, which change and can be slow or blocked. This tool records a real run once: it runs the chosen adapter for a named company through a `RecordingClient`, a wrapper around the normal polite HTTP client that also writes every response to disk. It then saves `expected.json` with the company details, the number of jobs found and the first normalised job. The test suite ([tests/test_adapters.py](../../../../../backend/tests/test_adapters.py)) replays those files with no network and checks the adapter still produces the same result.

There is a second mode, `--replay`. After changing an adapter's parsing code, the developer can rebuild `expected.json` from the already-recorded responses instead of hitting the site again. If the changed adapter now makes a request that was never recorded, replay stops and asks for a fresh live recording.

Usage (from `backend/`):

    uv run python -m jobhunt.adapters.record_fixture <adapter_name> "<Company name>"
    uv run python -m jobhunt.adapters.record_fixture <adapter_name> --replay

## Where it fits

- Uses [registry.py](registry.md) (`adapter_by_name`), [runner.py](runner.md) (`company_ref`, so `overrides.yaml` applies), and [base.py](base.md) (`finalize_job`, `CompanyRef`).
- Uses `RecordingClient` / `ReplayClient` from [crawl/recording.py](../crawl/recording.md) and `PoliteClient` from [crawl/polite.py](../crawl/polite.md).
- Reads the `companies` table through [db.py](../db.md) / [models.py](../models.md) to find the company by exact name.
- Writes to `backend/tests/fixtures/<adapter_name>/`.

## Functions and classes

### `FIXTURES` (constant)
- `backend/tests/fixtures` (computed from this file's location).

### `async replay(adapter_name) -> None`
- **What it does:** Rebuilds `expected.json` for an adapter from its recorded responses.
- **Inputs:** adapter name (e.g. `"greenhouse"`).
- **Steps:** reads the existing `expected.json`, rebuilds the `CompanyRef` from its `company` entry, runs `fetch_jobs` through a `ReplayClient` over the fixture folder, normalises and finalises each job.
- **Side effects:** overwrites `expected.json` (`job_count` and `first_job` updated). Exits with an error message if any request was missing from the recording.

### `async main(adapter_name, company_name) -> None`
- **What it does:** Records a live run.
- **Inputs:** adapter name and the exact company name as stored in the database.
- **Steps:** loads the company (exits if not found), builds its `CompanyRef`, opens a `PoliteClient` with caching turned off (`cache_ttl_seconds=0`, so every response is fresh), wraps it in a `RecordingClient` pointed at the fixture folder, runs `fetch_jobs`, then normalises and finalises the jobs.
- **Side effects:** network requests to the real site (with the client's usual robots.txt checks and rate limits); writes response files and `expected.json` (`company`, `job_count`, `first_job`) into `tests/fixtures/<adapter_name>/`; prints a summary line.

### Command-line entry
- If the second argument is `--replay`, runs `replay(argv[1])`; otherwise `main(argv[1], argv[2])`.

## Data in and out

- **Reads:** `companies` table; `tests/fixtures/<adapter>/expected.json` and recorded responses in replay mode.
- **Writes:** recorded responses and `expected.json` under `backend/tests/fixtures/<adapter_name>/`.
- **Network:** whatever the adapter calls (live mode only).

## Gotchas and limits

- One fixture folder per adapter: recording a different company for the same adapter adds its responses to the same folder and replaces `expected.json`.
- An unknown adapter name is not checked: `adapter_by_name` returns `None` and the script fails with a Python error rather than a friendly message.
- `expected.json` stores only the first job in full, plus the count; it is a regression check, not a full snapshot.
