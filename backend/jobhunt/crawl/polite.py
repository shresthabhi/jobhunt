"""Polite HTTP: robots.txt (RFC 9309, unless config.yaml turns it off), per-domain rate limit, disk cache, retries with backoff.

Shared by discovery and adapters. The same DomainLimiter also gates Playwright navigations.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import ssl
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import truststore
from protego import Protego

from jobhunt.crawl import progress
from jobhunt.settings import get_settings, load_user_config, respect_robots_txt

log = logging.getLogger(__name__)

ROBOTS_AGENT = "jobhunt-personal"
MAX_CRAWL_DELAY = 30.0
# Shared ATS infrastructure that throttles per client IP across all tenants.
DOMAIN_DELAYS = {"myworkdayjobs.com": 3.0, "myworkdaysite.com": 3.0}
# Platforms where each customer has its own host and one failing customer says little about the
# others (Oracle HCM). A 429/503 pauses and slows only that customer's host. All of them together
# still share the normal spacing; when several hosts refuse us it may be our IP that is limited, so
# each further one doubles the shared spacing, up to MAX_SHARED_DELAY.
PER_HOST_DOMAINS = {"oraclecloud.com"}
MAX_SHARED_DELAY = 4.0
# Longest pause we sit through for one 429/503. A site asking for more than this is not retried
# this run (the response is returned as-is and the company is recorded as failed).
MAX_BACKOFF_S = 300.0
# Cache headers kept so a stale entry can be revalidated with If-None-Match / If-Modified-Since.
_KEPT_HEADERS = ("content-type", "date", "etag", "last-modified")


# A Cloudflare "are you a browser?" page (header cf-mitigated: challenge) sent with HTTP 429 is not
# a rate limit: waiting and retrying does not clear it, and it is never solved or worked around.
# One pause per challenge; after this many in a row on a host, the run stops contacting it.
CHALLENGE_PAUSE_S = 30.0
CHALLENGES_BEFORE_STOP = 4
CHALLENGE_COOLDOWN_S = 3600.0


class HostDeferred(httpx.TransportError):
    """Not sent: the host answered only bot checks this run. Try the company again later.
    (A TransportError, so adapters keep what they already collected.)"""


def is_bot_challenge(status_code: int, headers: httpx.Headers) -> bool:
    return status_code == 429 and headers.get("cf-mitigated", "").lower() == "challenge"


def retry_after_seconds(value: str | None, now: datetime | None = None) -> float | None:
    """Retry-After as seconds: delta-seconds or an HTTP-date (RFC 9110 10.2.3); None if absent
    or unparseable."""
    value = (value or "").strip()
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())


class RobotsDisallowed(Exception):
    def __init__(self, url: str, reason: str):
        super().__init__(f"robots.txt disallows {url}: {reason}")
        self.url = url
        self.reason = reason


_TWO_LEVEL_SUFFIXES = {"co.in", "org.in", "net.in", "ac.in", "gov.in", "co.uk", "com.au", "com.sg"}


def rate_key(url: str) -> str:
    """Registrable domain (approx. eTLD+1), so all *.myworkdayjobs.com tenants share one slot."""
    host = (urlsplit(url).hostname or "").lower()
    labels = host.split(".")
    n = 3 if ".".join(labels[-2:]) in _TWO_LEVEL_SUFFIXES else 2
    return ".".join(labels[-n:])


def throttle_key(url: str) -> str:
    """What a pause, back-off or cooldown applies to: the registrable domain, or the full host on
    PER_HOST_DOMAINS."""
    domain = rate_key(url)
    return (urlsplit(url).hostname or "").lower() if domain in PER_HOST_DOMAINS else domain


def origin_of(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}".lower()


class DomainLimiter:
    """At most one request per `delay` seconds per registrable domain (or the robots Crawl-delay
    if larger). Pauses and back-off are kept per throttle_key()."""

    def __init__(self, delay: float):
        self.delay = delay
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}
        self._custom_delay: dict[str, float] = {k: max(v, delay) for k, v in DOMAIN_DELAYS.items()}
        self._paused_until: dict[str, float] = {}
        self._challenges: dict[str, int] = {}  # bot checks in a row, per host
        self._refusing: dict[str, set[str]] = {}  # PER_HOST_DOMAINS: hosts that throttled us

    def set_delay(self, host: str, delay: float) -> None:
        self._custom_delay[host] = min(max(delay, self.delay), MAX_CRAWL_DELAY)

    def delay_for(self, url: str) -> float:
        return max(
            self._custom_delay.get(throttle_key(url), self.delay),
            self._custom_delay.get(rate_key(url), self.delay),
        )

    def throttled(self, url: str, pause_s: float) -> None:
        """The host said slow down (429/503): every request to it waits `pause_s` (shared by all
        concurrent companies on that host), and its per-request delay doubles for the rest of
        the run (capped at MAX_CRAWL_DELAY). On PER_HOST_DOMAINS only that customer's host is
        affected, until a second one refuses us too."""
        host = throttle_key(url)
        self._paused_until[host] = max(
            self._paused_until.get(host, 0.0), time.monotonic() + pause_s
        )
        self._custom_delay[host] = min(self.delay_for(url) * 2, MAX_CRAWL_DELAY)
        domain = rate_key(url)
        if host != domain:
            refusing = self._refusing.setdefault(domain, set())
            if refusing and host not in refusing:
                shared = self._custom_delay.get(domain, self.delay)
                self._custom_delay[domain] = max(shared, min(shared * 2, MAX_SHARED_DELAY))
            refusing.add(host)
        from jobhunt.crawl import cooldowns

        cooldowns.record(url, pause_s)  # the scheduler keeps away from this host for a while

    def challenged(self, url: str) -> None:
        """The host answered with a bot check. Pause it once, keep the normal request spacing
        (slowing down doesn't clear a challenge, it only makes the companies that do get through
        time out), and after CHALLENGES_BEFORE_STOP in a row leave the host alone for a while."""
        host = throttle_key(url)
        self._challenges[host] = n = self._challenges.get(host, 0) + 1
        self._paused_until[host] = max(
            self._paused_until.get(host, 0.0), time.monotonic() + CHALLENGE_PAUSE_S
        )
        if n == CHALLENGES_BEFORE_STOP:
            from jobhunt.crawl import cooldowns

            log.warning("%s: %d bot checks in a row; leaving it alone", host, n)
            cooldowns.record(url, CHALLENGE_COOLDOWN_S)

    def answered(self, url: str) -> None:
        """A normal answer: the host is serving us. An open breaker stays open for this run."""
        host = throttle_key(url)
        if self._challenges.get(host, 0) < CHALLENGES_BEFORE_STOP:
            self._challenges[host] = 0

    def check_open(self, url: str) -> None:
        host = throttle_key(url)
        if (n := self._challenges.get(host, 0)) >= CHALLENGES_BEFORE_STOP:
            raise HostDeferred(f"{host} answered {n} requests in a row with a bot check")

    async def _space(self, key: str) -> None:
        """Sleep until `key`'s delay has passed since its last request (caller holds its lock)."""
        delay = self._custom_delay.get(key, self.delay)
        elapsed = time.monotonic() - self._last.get(key, 0.0)
        if elapsed < delay:
            await asyncio.sleep(delay - elapsed)
        self._last[key] = time.monotonic()

    async def wait(self, url: str) -> None:
        host, domain = throttle_key(url), rate_key(url)
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            pause = self._paused_until.get(host, 0.0) - time.monotonic()
            if pause > 0:
                await asyncio.sleep(pause)
            self.check_open(url)  # may have been decided while this request was queued
            await self._space(host)
            if domain != host:  # the domain's lock is not held during a host's pause or back-off
                async with self._locks.setdefault(domain, asyncio.Lock()):
                    await self._space(domain)
        progress.request_sent(url)


@dataclass
class RobotsVerdict:
    allowed: bool
    reason: str


class RobotsCache:
    """RFC 9309: 2xx -> parse (longest match wins); 4xx -> no restrictions; 5xx/unreachable ->
    full disallow. Uses Protego because urllib.robotparser applies first-match, not longest."""

    def __init__(self, client: httpx.AsyncClient, limiter: DomainLimiter, enabled: bool = True):
        self._client = client
        self._enabled = enabled
        self._limiter = limiter
        self._parsers: dict[str, Protego | str] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _load(self, origin: str) -> Protego | str:
        url = f"{origin}/robots.txt"
        r = None
        for attempt in range(3):
            try:
                await self._limiter.wait(url)
                r = await self._client.get(url, follow_redirects=True, timeout=20)
                break
            except httpx.HTTPError as e:
                err = f"{type(e).__name__}: {str(e)[:120]}"
                await asyncio.sleep(2**attempt + random.random())
        if r is None:
            return f"robots.txt unreachable ({err}) -> treated as disallow-all"
        if r.status_code >= 500:
            return f"robots.txt HTTP {r.status_code} -> treated as disallow-all"
        if 400 <= r.status_code < 500:
            return Protego.parse("")  # RFC 9309 2.3.1.3: unavailable -> no restrictions
        rp = Protego.parse(r.text)
        delay = rp.crawl_delay(ROBOTS_AGENT)
        if delay:
            self._limiter.set_delay(rate_key(origin), float(delay))
        return rp

    async def check(self, url: str) -> RobotsVerdict:
        if not self._enabled:
            return RobotsVerdict(True, "robots.txt not checked (crawl.respect_robots_txt: false)")
        origin = origin_of(url)
        lock = self._locks.setdefault(origin, asyncio.Lock())
        async with lock:
            if origin not in self._parsers:
                self._parsers[origin] = await self._load(origin)
        rp = self._parsers[origin]
        if isinstance(rp, str):
            return RobotsVerdict(False, rp)
        if rp.can_fetch(url, ROBOTS_AGENT):
            return RobotsVerdict(True, "allowed")
        return RobotsVerdict(False, f"Disallow rule in {origin}/robots.txt")


@dataclass
class CachedResponse:
    url: str
    status_code: int
    headers: dict[str, str]
    text: str
    from_cache: bool = False
    challenged: bool = False  # a bot-check page, not the site's answer

    def json(self):
        return json.loads(self.text)

    @property
    def is_json(self) -> bool:
        return "json" in self.headers.get("content-type", "") or self.text.lstrip()[:1] in "[{"


class PoliteClient:
    def __init__(
        self,
        cache_dir: Path | None = None,
        cache_ttl_seconds: float = 12 * 3600,
        max_retries: int = 3,
        limiter: DomainLimiter | None = None,
        detail_ttl_seconds: float | None = None,
    ):
        s = get_settings()
        self.user_agent = s.user_agent
        self.limiter = limiter or DomainLimiter(s.per_domain_delay_seconds)
        self.client = httpx.AsyncClient(
            headers={"User-Agent": s.user_agent, "Accept": "application/json, text/html;q=0.9"},
            timeout=s.http_timeout_seconds,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            # OS trust store (fills in missing intermediate certs like browsers do); still verifies.
            verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        )
        self.robots = RobotsCache(self.client, self.limiter, enabled=respect_robots_txt())
        self.cache_dir = cache_dir or (s.data_dir / "cache" / "http")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_ttl = cache_ttl_seconds
        # Job detail pages change far less often than listings: reuse them for longer
        # (config.yaml crawl.detail_cache_hours). Never shorter than the normal TTL.
        if detail_ttl_seconds is None:
            hours = (load_user_config().get("crawl") or {}).get("detail_cache_hours", 72)
            detail_ttl_seconds = float(hours) * 3600
        self.detail_ttl = max(detail_ttl_seconds, cache_ttl_seconds)
        self.max_retries = max_retries

    async def aclose(self) -> None:
        await self.client.aclose()

    async def __aenter__(self) -> PoliteClient:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    def _cache_path(self, method: str, url: str, body: str | None) -> Path:
        key = hashlib.sha256(f"{method} {url} {body or ''}".encode()).hexdigest()
        return self.cache_dir / key[:2] / f"{key}.json"

    async def request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict | list | None = None,
        form: dict | None = None,
        headers: dict[str, str] | None = None,
        use_cache: bool = True,
        detail: bool = False,
        retry_on_throttle: bool = True,
        store: bool = True,
    ) -> CachedResponse:
        """`detail=True` marks a per-job detail fetch: its cached copy is reused for
        `detail_ttl` instead of `cache_ttl`. A stale cached copy carrying an ETag or
        Last-Modified is revalidated; a 304 reuses it without downloading the body again.
        Set `retry_on_throttle=False` to pause the host on 429/503 and return immediately.
        `store=False` keeps the answer out of the disk cache (one address, many answers)."""
        body = (
            json.dumps(json_body if json_body is not None else form, sort_keys=True)
            if (json_body is not None or form is not None)
            else None
        )
        accept = (headers or {}).get("Accept", "")
        path = self._cache_path(method, url, f"{body or ''}|{accept}")
        ttl = self.detail_ttl if detail else self.cache_ttl
        stale: dict | None = None
        if use_cache and path.exists():
            d = json.loads(path.read_text())
            if time.time() - path.stat().st_mtime < ttl:
                progress.response(url, d["status_code"], cached=True)
                return CachedResponse(d["url"], d["status_code"], d["headers"], d["text"], True)
            if d.get("status_code") == 200:
                stale = d
        send_headers = dict(headers or {})
        if stale is not None:
            if etag := stale["headers"].get("etag"):
                send_headers["If-None-Match"] = etag
            if last_mod := stale["headers"].get("last-modified"):
                send_headers["If-Modified-Since"] = last_mod

        verdict = await self.robots.check(url)
        if not verdict.allowed:
            raise RobotsDisallowed(url, verdict.reason)

        self.limiter.check_open(url)
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            await self.limiter.wait(url)
            try:
                r = await self.client.request(
                    method, url, json=json_body, data=form, headers=send_headers or None
                )
            except httpx.TransportError as e:
                last_exc = e
                progress.note(
                    f"{type(e).__name__} on {url[:120]}; retry {attempt + 1}/{self.max_retries}"
                )
                log.warning(
                    "transport error %s %s (attempt %d): %s %s",
                    method,
                    url,
                    attempt,
                    type(e).__name__,
                    e,
                )
            else:
                progress.response(url, r.status_code)
                if is_bot_challenge(r.status_code, r.headers):
                    self.limiter.challenged(url)
                    progress.note(f"HTTP {r.status_code}: bot check; not retrying")
                    return CachedResponse(str(r.url), r.status_code, {}, r.text, challenged=True)
                if r.status_code < 400:
                    self.limiter.answered(url)
                if r.status_code == 304 and stale is not None:
                    path.touch()  # still current: reuse the stored body for another TTL
                    return CachedResponse(
                        stale["url"], stale["status_code"], stale["headers"], stale["text"], True
                    )
                if r.status_code == 429 or r.status_code >= 500:
                    last_exc = httpx.HTTPStatusError(
                        f"HTTP {r.status_code}", request=r.request, response=r
                    )
                    asked = retry_after_seconds(r.headers.get("retry-after"))
                    if asked is not None:
                        wait = asked
                    elif r.status_code == 429:  # rate limited: back off hard (30s, 60s, 120s)
                        wait = 30.0 * 2**attempt
                    else:
                        wait = 2**attempt
                    if r.status_code in (429, 503):
                        # the whole host is told to slow down, not just this request
                        self.limiter.throttled(url, wait)
                        if not retry_on_throttle:
                            progress.note(f"HTTP {r.status_code}: host paused; deferring request")
                            break
                    if asked is not None and asked > MAX_BACKOFF_S:
                        progress.note(
                            f"HTTP {r.status_code}: site asks to wait {asked:.0f}s; "
                            "not retrying this run"
                        )
                        break
                    if attempt < self.max_retries:
                        progress.note(
                            f"HTTP {r.status_code}: backing off {min(wait, MAX_BACKOFF_S):.0f}s "
                            f"(retry {attempt + 1}/{self.max_retries})"
                        )
                        if r.status_code not in (429, 503):  # 429/503 wait in limiter.wait()
                            await asyncio.sleep(min(wait, MAX_BACKOFF_S) + random.random())
                    continue
                resp = CachedResponse(
                    str(r.url),
                    r.status_code,
                    {k.lower(): v for k, v in r.headers.items() if k.lower() in _KEPT_HEADERS},
                    r.text,
                )
                if store and (r.status_code < 300 or r.status_code == 404):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps(resp.__dict__))
                return resp
            if attempt < self.max_retries:
                await asyncio.sleep(2**attempt + random.random())
        assert last_exc is not None
        if isinstance(last_exc, httpx.HTTPStatusError):
            r = last_exc.response
            return CachedResponse(str(r.url), r.status_code, {}, r.text)
        raise last_exc

    async def get(self, url: str, **kw) -> CachedResponse:
        return await self.request("GET", url, **kw)

    async def download(self, url: str, dest_dir: Path, max_bytes: int = 20_000_000) -> Path:
        """Save a file (e.g. a PDF job description) as-is. robots.txt (if enabled) + rate limit apply."""
        verdict = await self.robots.check(url)
        if not verdict.allowed:
            raise RobotsDisallowed(url, verdict.reason)
        await self.limiter.wait(url)
        dest_dir.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]", "_", url.split("?")[0].rstrip("/").rsplit("/", 1)[-1])[
            :120
        ]
        dest = dest_dir / (name or "attachment")
        size = 0
        async with self.client.stream("GET", url, headers={"Accept": "*/*"}) as r:
            if r.status_code != 200:
                raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
            with dest.open("wb") as f:
                async for chunk in r.aiter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        f.close()
                        dest.unlink(missing_ok=True)
                        raise ValueError(f"attachment larger than {max_bytes} bytes")
                    f.write(chunk)
        return dest

    async def get_html(self, url: str, **kw) -> CachedResponse:
        """GET asking for HTML (some sites content-negotiate JSON for our default Accept)."""
        headers = {
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            **kw.pop("headers", {}),
        }
        return await self.request("GET", url, headers=headers, **kw)

    async def post(self, url: str, **kw) -> CachedResponse:
        return await self.request("POST", url, **kw)

    def discard_cached_post(self, url: str, body: dict) -> None:
        """Discard a JSON POST response cached without an explicit Accept header."""
        key_body = f"{json.dumps(body, sort_keys=True)}|"
        self._cache_path("POST", url, key_body).unlink(missing_ok=True)
