# `backend/jobhunt/crawl/progress.py`

**Source:** [progress.py](../../../../../backend/jobhunt/crawl/progress.py)
**In one sentence:** Tiny helpers that let the HTTP client and rate limiter report "what is happening right now" for the company currently being scraped, feeding the live progress view.

## What it does

During a scrape many companies are processed at the same time (concurrently, as asyncio tasks). The scrape runner gives each company a small dictionary describing its live state, stored in `CURRENT`, a **ContextVar**: a Python variable whose value is private to each running task, so concurrent companies never overwrite each other's progress. The functions here update that dictionary: count requests, remember the last URL and HTTP status, count cache hits, and record notable events like back-offs.

Outside a scrape (discovery, tools, tests) `CURRENT` is `None` and every function does nothing.

## Where it fits

- `CURRENT` is set per company by [live.py](../live.md), which also writes the dictionaries out as the live snapshot file read by `GET /scrape/live` ([api/admin.py](../api/admin.md)).
- Called by [polite.py](polite.md) (`request_sent` from `DomainLimiter.wait`, `response` for network and cached responses, `note` for retries and back-offs), by [scrape.py](../scrape.md) (`stage`: normalizing, downloading attachments, waiting for the database, saving), and by several adapters (`stage`, e.g. "fetching job details 3/40"). Browser page loads report `request_sent` indirectly, because they go through `DomainLimiter.wait`.

## Functions and classes

### `CURRENT: ContextVar[dict | None]`
- The current company's progress dictionary, or `None`.

### `_now() -> str`
- Current UTC time as an ISO string with seconds.

### `note(activity) -> None`
- Sets `activity` and `activity_at`. Used for back-offs, retries, stage changes.

### `stage(name) -> None`
- Sets `stage` and clears `activity`.

### `request_sent(url) -> None`
- Increments `requests`; sets `last_url` (first 300 chars) and `last_request_at`. Called each time a request actually goes out, HTTP or browser navigation.

### `response(url, status, cached=False) -> None`
- Sets `last_status`. For cached responses, also increments `cache_hits` and sets `last_url`.

## Data in and out

- Only mutates the in-memory dictionary. No files, DB or network.
