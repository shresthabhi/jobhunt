"""Rate-limit backoff, conditional requests, detail cache TTL and scrape batches (CLI --batch)."""

from __future__ import annotations

import asyncio
import os
import time as _time
from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import respx

from jobhunt import batching
from jobhunt.crawl import cooldowns, polite
from jobhunt.crawl.polite import DomainLimiter, PoliteClient, retry_after_seconds

# ---------------------------------------------------------------- Retry-After / backoff


def test_retry_after_seconds_and_http_date():
    now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
    assert retry_after_seconds("120") == 120.0
    assert retry_after_seconds("Mon, 30 Nov 2026 12:02:00 GMT", now) == 120.0
    assert retry_after_seconds("Mon, 30 Nov 2026 11:00:00 GMT", now) == 0.0  # in the past
    assert retry_after_seconds("soon") is None
    assert retry_after_seconds(None) is None


def test_throttled_pauses_host_and_doubles_delay():
    lim = DomainLimiter(1.0)
    lim.throttled("https://acme.wd1.myworkdayjobs.com/x", 5)
    assert lim.delay_for("https://other.wd5.myworkdayjobs.com/y") == 6.0  # shared host: 3 s -> 6 s
    lim.throttled("https://a.example.com/1", 5)
    lim.throttled("https://a.example.com/2", 5)
    assert lim.delay_for("https://a.example.com/") == 4.0
    for _ in range(10):
        lim.throttled("https://a.example.com/", 5)
    assert lim.delay_for("https://a.example.com/") == polite.MAX_CRAWL_DELAY
    assert lim.delay_for("https://unrelated.org/") == 1.0


ORACLE = "https://{}.fa.em2.oraclecloud.com/hcmRestApi/x"


def test_one_failing_oracle_customer_does_not_slow_the_others():
    bad, good, third = (ORACLE.format(h) for h in ("bad", "good", "third"))
    lim = DomainLimiter(1.0)
    for _ in range(10):
        lim.throttled(bad, 5)
    assert lim.delay_for(bad) == polite.MAX_CRAWL_DELAY
    assert lim.delay_for(good) == 1.0
    assert cooldowns.key(bad) in cooldowns.active()
    assert cooldowns.key(good) not in cooldowns.active()
    # several customers refusing us: maybe our IP is limited, so everyone slows, within a cap
    lim.throttled(good, 5)
    assert lim.delay_for(third) == 2.0
    lim.throttled(good, 5)  # the same host again does not count twice
    assert lim.delay_for(third) == 2.0
    for i in range(5):
        lim.throttled(ORACLE.format(f"more{i}"), 5)
    assert lim.delay_for(third) == polite.MAX_SHARED_DELAY


def test_oracle_hosts_share_spacing_but_not_a_pause():
    bad, a, b = (ORACLE.format(h) for h in ("bad2", "a", "b"))

    async def go():
        lim = DomainLimiter(0.05)
        lim.throttled(bad, 60)
        stuck = asyncio.create_task(lim.wait(bad))
        await asyncio.sleep(0)  # let it start sleeping out its pause
        t0 = _time.monotonic()
        await asyncio.wait_for(asyncio.gather(lim.wait(a), lim.wait(b), lim.wait(a)), 5)
        took = _time.monotonic() - t0
        assert not stuck.done()
        stuck.cancel()
        return took

    assert asyncio.run(go()) >= 0.09  # three requests to one platform: two gaps of 0.05 s


def _client(tmp_path, **kw) -> PoliteClient:
    c = PoliteClient(cache_dir=tmp_path, limiter=DomainLimiter(0.0), **kw)
    c.robots._enabled = False
    return c


@respx.mock
def test_429_pauses_then_retries(tmp_path, monkeypatch):
    slept: list[float] = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(polite.asyncio, "sleep", fake_sleep)
    route = respx.get("https://jobs.example.com/api").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json={}),
        ]
    )

    async def go():
        async with _client(tmp_path) as c:
            r = await c.get("https://jobs.example.com/api")
            return r, c.limiter.delay_for("https://jobs.example.com/")

    r, delay = asyncio.run(go())
    assert r.status_code == 200 and route.call_count == 2
    assert any(6.5 < s <= 7.0 for s in slept)  # the host-wide pause honoured Retry-After
    assert delay == 0.0  # doubled from 0 stays 0 (test limiter); doubling itself tested above


@respx.mock
def test_huge_retry_after_is_not_waited_for(tmp_path, monkeypatch):
    monkeypatch.setattr(polite.asyncio, "sleep", lambda s: asyncio.sleep(0))
    route = respx.get("https://jobs.example.com/api").mock(
        return_value=httpx.Response(429, headers={"Retry-After": "3600"})
    )

    async def go():
        async with _client(tmp_path) as c:
            return await c.get("https://jobs.example.com/api")

    assert asyncio.run(go()).status_code == 429
    assert route.call_count == 1


@respx.mock
def test_detail_can_yield_on_throttle_without_skipping_host_pause(tmp_path, monkeypatch):
    from jobhunt.crawl import cooldowns

    url = "https://jobs.example.com/api"
    pauses = []
    monkeypatch.setattr(cooldowns, "record", lambda url, seconds: pauses.append((url, seconds)))
    route = respx.get(url).respond(429, headers={"Retry-After": "45"})

    async def go():
        async with _client(tmp_path, max_retries=1) as c:
            return await c.get(url, detail=True, retry_on_throttle=False)

    assert asyncio.run(go()).status_code == 429
    assert route.call_count == 1 and pauses == [(url, 45.0)]


# ---------------------------------------------------------------- cache: conditional + detail TTL


def _age(tmp_path, seconds: float) -> None:
    for f in tmp_path.rglob("*.json"):
        t = _time.time() - seconds
        os.utime(f, (t, t))


@respx.mock
def test_stale_entry_revalidated_with_etag_and_304_reuses_body(tmp_path):
    url = "https://jobs.example.com/list"
    route = respx.get(url).mock(
        side_effect=[
            httpx.Response(200, json={"jobs": [1]}, headers={"ETag": '"v1"'}),
            httpx.Response(304),
        ]
    )

    async def go():
        async with _client(tmp_path, cache_ttl_seconds=60) as c:
            first = await c.get(url)
            _age(tmp_path, 3600)
            second = await c.get(url)
            return first, second

    first, second = asyncio.run(go())
    assert route.calls[1].request.headers["If-None-Match"] == '"v1"'
    assert second.json() == {"jobs": [1]} and second.from_cache
    assert first.headers["etag"] == '"v1"'


@respx.mock
def test_detail_pages_use_longer_ttl(tmp_path):
    url = "https://jobs.example.com/job/1"
    route = respx.get(url).mock(return_value=httpx.Response(200, json={"id": 1}))

    async def go():
        async with _client(tmp_path, cache_ttl_seconds=3600, detail_ttl_seconds=72 * 3600) as c:
            await c.get(url, detail=True)
            _age(tmp_path, 2 * 3600)  # older than the listing TTL, younger than the detail TTL
            await c.get(url, detail=True)
            assert route.call_count == 1
            await c.get(url)  # the same URL as a non-detail request is stale -> fetched
            assert route.call_count == 2

    asyncio.run(go())


# ---------------------------------------------------------------- batches


def _co(name, platform):
    return SimpleNamespace(
        name=name, slug=name.lower(), detected_platform=platform, board_token=None,
        api_endpoint=None, careers_url=None,
    )  # fmt: skip


def test_batches_spread_platforms_and_are_balanced():
    cos = [_co(f"W{i}", "Workday") for i in range(9)] + [
        _co(f"G{i}", "Greenhouse") for i in range(14)
    ]
    a = batching.assign(cos, 9)
    assert a == batching.assign(list(reversed(cos)), 9)  # deterministic, order-independent
    sizes = Counter(a.values())
    assert set(sizes) == set(range(9)) and max(sizes.values()) - min(sizes.values()) <= 1
    assert len({a[f"W{i}"] for i in range(9)}) == 9  # Workday companies all in different batches
    assert sum(len(batching.select(cos, i, 9)) for i in range(9)) == len(cos)
    assert batching.parse("3/9") == (2, 9) and batching.label(2, 9) == "batch 3/9"


# window and queue planning: tests/test_planner.py
