# `backend/jobhunt/crawl/polite.py`

**Source:** [polite.py](../../../../../backend/jobhunt/crawl/polite.py)
**In one sentence:** The HTTP client every adapter and the discovery step use to fetch web pages and APIs politely: it obeys robots.txt, spaces out requests per website, backs off when a site says "too many requests", retries failures, and caches responses on disk.

## What it does

Scraping ~740 companies means many thousands of requests. Sending them as fast as possible would overload sites and get the scraper blocked. `PoliteClient` wraps the `httpx` library (an HTTP client for Python) and adds five behaviours:

1. **robots.txt.** Before fetching any URL it reads that site's `robots.txt` (the file where a site says which paths automated clients may visit) and refuses disallowed URLs by raising `RobotsDisallowed`. This follows RFC 9309, the robots.txt standard. It can be switched off with `crawl.respect_robots_txt: false` in `config.yaml`.
2. **Per-domain delay.** At most one request per `per_domain_delay_seconds` (default 1 s) to the same registrable domain. Some shared platforms get a longer delay (Workday: 3 s), and a site's own `Crawl-delay` in robots.txt is honoured (capped at 30 s).
3. **Back-off on 429/503.** HTTP 429 ("Too Many Requests") and 503 ("Service Unavailable") mean "slow down". The client pauses **the whole host**, not just the one request, so every concurrent company on that host waits. It also doubles that host's delay for the rest of the run and records a cooldown on disk so the scheduler stays away for a while (see [cooldowns.py](cooldowns.md)). On Oracle (`PER_HOST_DOMAINS`) "the host" is one customer's host, so one failing customer does not slow the others.
   **Bot checks are different.** A 429 with the header `cf-mitigated: challenge` is Cloudflare asking for a browser, not a rate limit. It is never solved or worked around, and not retried. The host is paused for 30 s with its normal spacing kept; after `CHALLENGES_BEFORE_STOP` (4) in a row the host gets a 1-hour cooldown and further requests raise `HostDeferred` without being sent.
4. **Retries.** Network errors and 5xx/429 responses are retried (default 3 retries) with growing waits.
5. **Disk cache.** Successful responses (and 404s) are saved as JSON files. A repeat request within the TTL (time to live) is served from disk without touching the network. After the TTL, if the saved copy has an `ETag` or `Last-Modified` header, the client asks the site "has this changed?" and reuses the saved body on a `304 Not Modified` answer.

The same `DomainLimiter` also gates browser (Playwright) page loads in discovery and in browser adapters, so the delay applies whether a site is fetched by HTTP or by a headless browser.

## Where it fits

- Created by [scrape.py](../scrape.md) (one client for a scrape run, `cache_ttl_seconds=args.cache_ttl`), [discover.py](../discover.md) (6-hour TTL), [tools/inspect_site.py](../tools/inspect_site.md) and [adapters/record_fixture.py](../adapters/record_fixture.md) (TTL 0).
- Used by every adapter in [adapters/](../adapters/README.md), by [discovery/probes.py](../discovery/probes.md) and [discovery/browser.py](../discovery/browser.md) (`robots.check`, `limiter.wait`, `rate_key`).
- Reports into [progress.py](progress.md) (live per-company progress) and [cooldowns.py](cooldowns.md) (host cooldowns that outlive the run).
- Wrapped by [recording.py](recording.md) for test fixtures.
- Settings from [settings.py](../settings.md): `user_agent`, `per_domain_delay_seconds`, `http_timeout_seconds`, `data_dir`; `config.yaml` `crawl.respect_robots_txt`, `crawl.detail_cache_hours`.

## Functions and classes

### Constants
- `ROBOTS_AGENT = "jobhunt-personal"`: the name matched against robots.txt `User-agent` groups.
- `MAX_CRAWL_DELAY = 30.0`: upper limit for any per-host delay.
- `DOMAIN_DELAYS = {"myworkdayjobs.com": 3.0, "myworkdaysite.com": 3.0}`: Workday throttles per client IP across all its customers, so all Workday tenants share one slower slot.
- `PER_HOST_DOMAINS = {"oraclecloud.com"}`: platforms where a pause, back-off or cooldown applies to one customer's host instead of the whole domain. The customers still share the normal 1 s spacing.
- `MAX_SHARED_DELAY = 4.0`: when a second (third, ...) host on such a platform refuses us, our IP may be the one limited, so the shared spacing doubles each time, up to this.
- `MAX_BACKOFF_S = 300.0`: the longest single wait the client will sit through for a 429/503. If a site asks (via `Retry-After`) for more, the request is not retried this run.
- `_KEPT_HEADERS = ("content-type", "etag", "last-modified")`: the only response headers stored in the cache.

### `retry_after_seconds(value, now=None) -> float | None`
- **What it does:** parses a `Retry-After` header, which is either a number of seconds or an HTTP date. Returns seconds to wait (never negative), or `None` if absent or unparseable.

### `class RobotsDisallowed(Exception)`
- Raised when robots.txt forbids a URL (or robots.txt could not be fetched). Carries `url` and `reason`.

### `rate_key(url) -> str`
- **What it does:** the "registrable domain" of a URL, approximately (e.g. `acme.wd5.myworkdayjobs.com` -> `myworkdayjobs.com`; `careers.acme.co.in` -> `acme.co.in`). Request spacing is keyed by this; pauses and cooldowns by `throttle_key`.
- **Notes:** a small hard-coded list of two-level suffixes (`co.in`, `org.in`, `net.in`, `ac.in`, `gov.in`, `co.uk`, `com.au`, `com.sg`); other country suffixes like `co.jp` are treated as if the last two labels were the domain.

### `throttle_key(url) -> str`
- What a pause, back-off or cooldown applies to: `rate_key(url)`, or the full host on `PER_HOST_DOMAINS` (`acme.fa.em2.oraclecloud.com`).

### `origin_of(url) -> str`
- `scheme://host[:port]`, lower-cased. robots.txt is cached per origin.

### `class DomainLimiter`
Enforces spacing between requests to the same domain. Async-safe: one lock per domain, so concurrent tasks queue up.
- `__init__(delay)`: base delay; Workday domains start at `max(3.0, delay)`.
- `set_delay(host, delay)`: set a domain's delay (used for robots `Crawl-delay`), clamped to `[base delay, 30 s]`.
- `delay_for(url) -> float`: current delay for that URL: the larger of its host's and its domain's.
- `throttled(url, pause_s)`: the host said slow down. Every request to the same `throttle_key` now waits until `now + pause_s` (the later of any existing pause); its delay doubles (max 30 s) for the rest of the run; and [cooldowns.record](cooldowns.md) writes a cross-run cooldown to disk.
- `async wait(url)`: call before each request. Under the domain's lock: sleep out any pause, then sleep until `delay` seconds have passed since the last request to that domain, then record "now" as the last request time. On `PER_HOST_DOMAINS` the host's lock is taken first, then the domain's just for the shared spacing, so a paused host does not block the others. Afterwards reports `progress.request_sent(url)`.

### `class RobotsVerdict` (dataclass)
- `allowed: bool`, `reason: str`.

### `class RobotsCache`
Fetches and remembers each origin's robots.txt for the life of the client.
- `__init__(client, limiter, enabled=True)`.
- `async _load(origin)`: fetches `<origin>/robots.txt` (through the limiter; up to 3 attempts on network errors with 1, 2, 4 s + jitter waits; follows redirects; 20 s timeout). Per RFC 9309:
  - 2xx: parse it with Protego (a parser that applies the "longest matching rule wins" rule correctly; Python's built-in `urllib.robotparser` uses first match). If it has a `Crawl-delay` for our agent, apply it to the domain.
  - 4xx: treat as "no restrictions".
  - 5xx or unreachable: treat as "disallow everything", stored as a reason string.
- `async check(url) -> RobotsVerdict`: if disabled, always allowed (reason says it was not checked). Otherwise loads the origin once (under a per-origin lock) and asks `can_fetch(url, "jobhunt-personal")`.

### `class CachedResponse` (dataclass)
What every request returns, whether from the network or the cache.
- Fields: `url` (final URL after redirects), `status_code`, `headers` (only content-type/etag/last-modified, lower-case keys), `text`, `from_cache`.
- `json()`: parse `text` as JSON.
- `is_json` (property): content-type contains `json`, or the text starts with `[` or `{`.

### `class PoliteClient`
- **`__init__(cache_dir=None, cache_ttl_seconds=12*3600, max_retries=3, limiter=None, detail_ttl_seconds=None)`**
  - Builds an `httpx.AsyncClient` with the configured User-Agent, `Accept: application/json, text/html;q=0.9`, the configured timeout (default 30 s), redirects followed, at most 20 connections, and TLS verification through the operating system's trust store (`truststore`), which, like a browser, can fill in missing intermediate certificates.
  - Cache folder: `<data_dir>/cache/http/` unless given.
  - `cache_ttl`: default 12 hours.
  - `detail_ttl`: TTL for per-job detail pages, from `config.yaml` `crawl.detail_cache_hours` (default 72 h), never shorter than `cache_ttl`.
  - Usable as `async with PoliteClient() as c:`; `aclose()` closes connections.
- **`_cache_path(method, url, body) -> Path`**: `cache_dir/<first 2 hex chars>/<sha256>.json`, where the hash covers method, URL, request body and the `Accept` header.
- **`async request(method, url, *, json_body=None, form=None, headers=None, use_cache=True, detail=False) -> CachedResponse`**: the core. Steps:
  1. **Cache lookup** (if `use_cache`): if the cache file is younger than the TTL (`detail_ttl` when `detail=True`, else `cache_ttl`; age = file modification time), return it (`from_cache=True`). If it is older but was a 200, keep it as `stale` and add `If-None-Match` (from `etag`) and/or `If-Modified-Since` (from `last-modified`) to the request.
  2. **robots.txt**: `RobotsDisallowed` if not allowed. (Checked after the cache, so cached copies are served without a robots check.)
  3. **Send**, up to `max_retries + 1` attempts, each after `limiter.wait(url)`:
     - Network/transport error: note it, wait `2^attempt` s + jitter, retry.
     - `304` with a stale copy: touch the cache file (restarting its TTL) and return the stored body.
     - `429` or `>= 500`: compute a wait: the `Retry-After` value if given; else for 429: 30, 60, 120 s (`30 * 2^attempt`); else `2^attempt` s. For 429 and 503, call `limiter.throttled(url, min(wait, 300))` so the whole domain pauses (the next attempt's `limiter.wait` does the waiting). For other 5xx, sleep here. If `Retry-After` asks for more than 300 s, stop retrying.
     - Anything else: build a `CachedResponse`. Write it to the cache if status `< 300` or `== 404`. Return it.
  4. **All attempts failed**: if the last failure was an HTTP status, return that response (status and text, no headers). If it was a network error, raise it.
- **`async get(url, **kw)`**, **`async post(url, **kw)`**: shortcuts for `request`.
- **`async get_html(url, **kw)`**: GET with `Accept: text/html,application/xhtml+xml;q=0.9,*/*;q=0.8`, for sites that would otherwise return JSON to the default Accept header. Caller headers override.
- **`async download(url, dest_dir, max_bytes=20_000_000) -> Path`**: saves a file (e.g. a PDF job description) as-is. Checks robots.txt and waits on the limiter, then streams the body to `dest_dir/<sanitised last URL segment>` (or `attachment`). Raises `httpx.HTTPStatusError` for non-200 and `ValueError` (deleting the partial file) above `max_bytes`.

## Data in and out

- **Network:** any URL an adapter or discovery asks for; `<origin>/robots.txt` once per origin per client.
- **Files written:** `data/cache/http/xx/<sha256>.json` with `{url, status_code, headers, text, from_cache}`; downloaded attachments wherever the caller says; `data/scrape/host_cooldowns.json` via cooldowns.
- **Files read:** the same cache files; `config.yaml`.
- **DB:** none.

## Gotchas and limits

- **Rate limit is per registrable domain, not per host.** All subdomains of `example.com` share one slot. That is deliberate for multi-tenant platforms (all Workday customers), but also means two unrelated companies on the same platform domain wait for each other. Back-off is per customer host on Oracle only (`PER_HOST_DOMAINS`).
- **Final failure returns, not raises:** after retries on 429/5xx the caller gets a `CachedResponse` with that status and must check `status_code`. Only network errors raise.
- **Downloads** are not cached, not retried, and do not react to 429/503 (no host pause).
- **Cache key** covers method, URL, body and `Accept` only. Requests that differ only in other headers (cookies, auth tokens, custom headers) share one cache entry.
- **404s are cached** for the TTL like successes; other 4xx (e.g. 403) are not.
- A stale entry is never used as a fallback when the site is down; it is only used on `304`.
- `is_json` returns `True` for an empty body (an empty string is "in" `"[{"` in Python), so a caller relying on it would then fail in `json()`.
- Pauses and doubled delays live in memory for one client (one run). Only the cooldown file survives the run.
- `RobotsCache` treats a robots.txt server error or an unreachable host as "disallow all" for the whole client lifetime; there is no re-check within a run.
