# `backend/jobhunt/crawl/`

The low-level fetching layer. Every request the project sends to a company's website or job platform, from discovery, adapters and tools, goes through the client in this folder, so politeness rules (robots.txt, per-domain delays, back-off, caching) are applied in one place.

| File | Summary |
|---|---|
| [__init__.py](__init__.md) | Empty package marker. |
| [polite.py](polite.md) | The shared HTTP client: robots.txt, one request per domain per second (3 s for Workday), whole-host pause on 429/503, retries, disk cache with ETag/Last-Modified revalidation, file downloads. |
| [cooldowns.py](cooldowns.md) | Remembers, across runs, which domains asked to slow down, so the scheduler skips them for at least 30 minutes. |
| [progress.py](progress.md) | Per-company live progress counters (requests, last URL, status, back-offs) fed by the HTTP client. |
| [recording.py](recording.md) | Record real responses into test fixtures and replay them offline. |
