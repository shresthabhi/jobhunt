"""Polite HTTP: robots.txt (RFC 9309), per-domain rate limit, disk cache, retries with backoff.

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
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import truststore
from protego import Protego

from jobhunt.crawl import progress
from jobhunt.settings import get_settings

log = logging.getLogger(__name__)

ROBOTS_AGENT = "jobhunt-personal"
MAX_CRAWL_DELAY = 30.0
# Shared ATS infrastructure that throttles per client IP across all tenants.
DOMAIN_DELAYS = {"myworkdayjobs.com": 3.0, "myworkdaysite.com": 3.0}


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


def origin_of(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}".lower()


class DomainLimiter:
    """At most one request per `delay` seconds per host (or the robots Crawl-delay if larger)."""

    def __init__(self, delay: float):
        self.delay = delay
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}
        self._custom_delay: dict[str, float] = {k: max(v, delay) for k, v in DOMAIN_DELAYS.items()}

    def set_delay(self, host: str, delay: float) -> None:
        self._custom_delay[host] = min(max(delay, self.delay), MAX_CRAWL_DELAY)

    async def wait(self, url: str) -> None:
        host = rate_key(url)
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            delay = self._custom_delay.get(host, self.delay)
            elapsed = time.monotonic() - self._last.get(host, 0.0)
            if elapsed < delay:
                await asyncio.sleep(delay - elapsed)
            self._last[host] = time.monotonic()
        progress.request_sent(url)


@dataclass
class RobotsVerdict:
    allowed: bool
    reason: str


class RobotsCache:
    """RFC 9309: 2xx -> parse (longest match wins); 4xx -> no restrictions; 5xx/unreachable ->
    full disallow. Uses Protego because urllib.robotparser applies first-match, not longest."""

    def __init__(self, client: httpx.AsyncClient, limiter: DomainLimiter):
        self._client = client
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
        self.robots = RobotsCache(self.client, self.limiter)
        self.cache_dir = cache_dir or (s.data_dir / "cache" / "http")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_ttl = cache_ttl_seconds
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
    ) -> CachedResponse:
        body = (
            json.dumps(json_body if json_body is not None else form, sort_keys=True)
            if (json_body is not None or form is not None)
            else None
        )
        accept = (headers or {}).get("Accept", "")
        path = self._cache_path(method, url, f"{body or ''}|{accept}")
        if use_cache and path.exists() and time.time() - path.stat().st_mtime < self.cache_ttl:
            d = json.loads(path.read_text())
            progress.response(url, d["status_code"], cached=True)
            return CachedResponse(d["url"], d["status_code"], d["headers"], d["text"], True)

        verdict = await self.robots.check(url)
        if not verdict.allowed:
            raise RobotsDisallowed(url, verdict.reason)

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            await self.limiter.wait(url)
            try:
                r = await self.client.request(
                    method, url, json=json_body, data=form, headers=headers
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
                if r.status_code == 429 or r.status_code >= 500:
                    last_exc = httpx.HTTPStatusError(
                        f"HTTP {r.status_code}", request=r.request, response=r
                    )
                    retry_after = r.headers.get("retry-after", "")
                    if retry_after.isdigit():
                        wait = float(retry_after)
                    elif r.status_code == 429:  # rate limited: back off hard (30s, 60s, 120s)
                        wait = 30.0 * 2**attempt
                    else:
                        wait = 2**attempt
                    if attempt < self.max_retries:
                        progress.note(
                            f"HTTP {r.status_code}: backing off {min(wait, 180):.0f}s "
                            f"(retry {attempt + 1}/{self.max_retries})"
                        )
                        await asyncio.sleep(min(wait, 180) + random.random())
                    continue
                resp = CachedResponse(
                    str(r.url),
                    r.status_code,
                    {k.lower(): v for k, v in r.headers.items() if k.lower() in ("content-type",)},
                    r.text,
                )
                if r.status_code < 300 or r.status_code == 404:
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
        """Save a file (e.g. a PDF job description) as-is. robots.txt + rate limit apply."""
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
