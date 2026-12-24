"""A Cloudflare bot check (429 + cf-mitigated: challenge) is the shared host refusing us, not a rate
limit and not a failure of one company: no retries, no growing delays, a stop after a few in a row,
and no long per-company waits afterwards."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx

from jobhunt import checkpoint, planner, scrape
from jobhunt.adapters import workday as wd
from jobhunt.adapters.base import CompanyRef
from jobhunt.crawl import cooldowns, polite
from jobhunt.crawl.polite import CachedResponse, HostDeferred, PoliteClient
from jobhunt.db import SessionLocal
from jobhunt.models import Company, CompanyRun, ScrapeRun

NY = ZoneInfo("America/New_York")
NOW = datetime(2032, 3, 3, 15, 0, tzinfo=NY)
NOW_UTC = NOW.astimezone(UTC).replace(tzinfo=None)
HOST = "bot.wd1.myworkdayjobs.com"
URL = f"https://{HOST}/wday/cxs/bot/Careers/jobs"
CHALLENGE = httpx.Response(429, headers={"cf-mitigated": "challenge"}, text="<html>")
OK = httpx.Response(200, json={"total": 0, "jobPostings": []})


@pytest.fixture
def fast(monkeypatch):
    recorded = []
    monkeypatch.setattr(polite, "CHALLENGE_PAUSE_S", 0.0)
    monkeypatch.setattr(polite, "DOMAIN_DELAYS", {})
    monkeypatch.setattr(cooldowns, "record", lambda url, s, now=None: recorded.append(s))
    return recorded


def _client(tmp_path):
    return PoliteClient(cache_dir=tmp_path, limiter=polite.DomainLimiter(0.0))


@respx.mock
def test_challenge_is_not_retried_and_stops_after_four(tmp_path, fast):
    route = respx.post(URL).mock(return_value=CHALLENGE)

    async def go():
        async with _client(tmp_path) as c:
            for i in range(polite.CHALLENGES_BEFORE_STOP):
                r = await c.post(URL, json_body={"i": i})
                assert r.challenged and r.status_code == 429
            assert c.limiter.delay_for(URL) == 0.0  # spacing unchanged, unlike a rate limit
            with pytest.raises(HostDeferred):
                await c.post(URL, json_body={"i": 99})

    asyncio.run(go())
    assert route.call_count == polite.CHALLENGES_BEFORE_STOP
    assert fast == [polite.CHALLENGE_COOLDOWN_S]  # one cooldown, when it stopped


@respx.mock
def test_an_answer_resets_the_count(tmp_path, fast):
    n = polite.CHALLENGES_BEFORE_STOP - 1
    route = respx.post(URL).mock(side_effect=[CHALLENGE] * n + [OK] + [CHALLENGE] * n)

    async def go():
        async with _client(tmp_path) as c:
            for i in range(2 * n + 1):
                await c.post(URL, json_body={"i": i})

    asyncio.run(go())
    assert route.call_count == 2 * n + 1
    assert fast == []


@respx.mock
def test_plain_429_still_backs_off(tmp_path, fast):
    respx.post(URL).respond(429, headers={"Retry-After": "0"})

    async def go():
        async with _client(tmp_path) as c:
            r = await c.post(URL, json_body={}, retry_on_throttle=False)
            assert r.status_code == 429 and not r.challenged

    asyncio.run(go())
    assert fast == [0.0]


# --------------------------------------------------------------------------- Workday filter memory

FACETS = [{"facetParameter": "locationCountry", "values": [{"descriptor": "India", "id": "IN1"}]}]
JOB = {"title": "SDE", "externalPath": "/job/Pune/SDE_R1", "postedOn": "Posted 30+ Days Ago"}


class Board:
    def __init__(self, filtered=200, total=1):
        self.filtered, self.total, self.sent = filtered, total, []

    async def post(self, url, json_body=None, **kw):
        applied = json_body["appliedFacets"]
        self.sent.append(applied)
        status = self.filtered if applied else 200
        body = {"total": self.total, "facets": FACETS, "jobPostings": [JOB] * self.total}
        return CachedResponse(url, status, {}, json.dumps(body), challenged=status == 429)


@pytest.fixture
def workday(monkeypatch, tmp_path):
    monkeypatch.setattr(
        wd, "load_user_config",
        lambda: {"scrape": {"countries": ["India"], "workday_detail_days": 7}},
    )  # fmt: skip
    monkeypatch.setattr(wd, "_filters_path", lambda: tmp_path / "filters.json")
    monkeypatch.setattr(wd.cooldowns, "active", lambda: {})

    def run(board):
        ref = CompanyRef(name="Bot", slug="bot", platform="Workday",
                         board_token=f"{HOST}|bot|Careers")  # fmt: skip
        return asyncio.run(wd.WorkdayAdapter().fetch_jobs(ref, board))

    return run


def test_filter_is_remembered_then_reread_when_it_stops_working(workday):
    first, second, rejected = Board(), Board(), Board(filtered=422)
    india = {"locationCountry": ["IN1"]}
    assert len(workday(first)) == len(workday(second)) == 1
    assert first.sent == [{}, india]
    assert second.sent == [india]  # one request instead of two
    workday(rejected)
    assert rejected.sent[:2] == [india, {}]  # falls back to reading the facets


def test_empty_result_from_remembered_filter_rereads_facets(workday):
    workday(Board())
    empty = Board(total=0)
    assert workday(empty) == []
    assert empty.sent[1] == {}


def test_bot_check_is_named_in_the_error(workday):
    with pytest.raises(wd.AdapterError, match=wd.BOT_CHECK) as e:
        workday(Board(filtered=429))
    assert scrape._classify(e.value)[0] == "FAILED"  # not BLOCKED, which waits a week


# ------------------------------------------------------------------------------------- scheduling


def _company(name, *errors, days_apart=1.0, first_ago=1.0):
    """A company whose latest runs failed with `errors` (newest first), OK before that."""
    with SessionLocal() as s:
        c = Company(name=name, slug=name, detected_platform="Greenhouse", board_token=name,
                    status="FAILED", last_success_at=NOW_UTC - timedelta(hours=30))  # fmt: skip
        s.add(c)
        s.flush()
        for i, err in enumerate([*errors, None]):
            at = NOW_UTC - timedelta(days=first_ago + i * days_apart + (0 if err else 1))
            run = ScrapeRun(kind="scrape", trigger="schedule", started_at=at, status="done")
            s.add(run)
            s.flush()
            s.add(CompanyRun(run_id=run.id, company_id=c.id, company_name=name, error=err,
                             status="FAILED" if err else "OK", duration_s=10, source="run",
                             finished_at=at))  # fmt: skip
        s.commit()
        return c.id


def test_only_the_companys_own_failures_cause_long_waits(no_run_history):
    bot = f"AdapterError: {wd.BOT_CHECK} (HTTP 429) from POST x"
    _company("bc-bot", *[bot] * 5)
    _company("bc-old-429", *["AdapterError: HTTP 429 from POST x"] * 5)
    _company("bc-outage", *["ConnectTimeout: "] * 5, first_ago=1.1)
    _company("bc-own", *["AdapterError: HTTP 404 from x"] * 5)
    due, skipped = planner.plan(NOW, NY)
    assert {"bc-bot", "bc-old-429", "bc-outage"} <= {p.name for p in due}
    assert "5 failures in a row" in {k.name: k.reason for k in skipped}["bc-own"]


def test_refused_today_goes_after_untried_and_is_capped(no_run_history):
    bot = f"AdapterError: {wd.BOT_CHECK} (HTTP 429) from POST x"
    hour = 1 / 24
    _company("bc-tried", *[bot] * 3, first_ago=hour, days_apart=hour)
    _company("bc-untried", "AdapterError: HTTP 429 from x")
    _company("bc-capped", *[bot] * planner.MAX_BOT_CHECKS_PER_DAY, first_ago=hour, days_apart=hour)
    due, skipped = planner.plan(NOW, NY)
    order = [
        p.name for p in due if p.name.startswith("bc-") and p.name in ("bc-tried", "bc-untried")
    ]
    assert order == ["bc-untried", "bc-tried"]
    assert "bot check" in {k.name: k.reason for k in skipped}["bc-capped"]


def test_time_limit_doubles_after_each_timeout(no_run_history):
    cid = _company("bc-slow", *["TimeoutError: stopped after 18 min (limit: 3x)"] * 3)
    assert scrape.timeouts_in_a_row()[cid] == 3
    assert planner.timeout_for(362, 600, 10_800, 0) == 1086
    assert planner.timeout_for(362, 600, 10_800, 3) == 8688
    assert planner.timeout_for(362, 600, 10_800, 9) == 10_800


def test_deferred_company_keeps_its_status_and_history(monkeypatch, no_run_history):
    cid = _company("bc-deferred")

    async def refuse(self, ref, client):
        raise HostDeferred("host refuses")

    monkeypatch.setattr(scrape, "adapter_for", lambda ref: _Refusing())
    monkeypatch.setattr(_Refusing, "fetch_jobs", refuse)
    with SessionLocal() as s:
        c = s.get(Company, cid)
        s.expunge(c)
        run_id = checkpoint.create_run(trigger="cli", scope=None, company_ids=[cid], options={})
    row = asyncio.run(scrape.run_company(SimpleNamespace(), c, run_id))
    assert row["status"] == "DEFERRED"
    checkpoint.record_company(run_id, row)
    with SessionLocal() as s:
        assert s.query(CompanyRun).filter_by(run_id=run_id).count() == 0
        assert s.get(ScrapeRun, run_id).companies_failed == 0
    checkpoint.finish(run_id, checkpoint.DONE)


def test_exact_companies_run_in_the_planners_order(no_run_history):
    for n in ("bc-order-a", "bc-order-b", "bc-order-c"):
        _company(n)
    given = ["bc-order-c", "bc-order-a", "bc-order-b", "bc-order-c"]
    args = SimpleNamespace(company=given, exact=True, adapter=None, batch=None)
    assert [c.name for c in scrape.select_companies(args)] == given[:3]


class _Refusing:
    name = "refusing"

    async def fetch_jobs(self, ref, client): ...
