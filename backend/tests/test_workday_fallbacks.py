"""Workday: a rejected country filter (HTTP 422) falls back to no filter plus local location
matching, and a 429 on detail requests keeps the listing instead of failing the company."""

import asyncio
import json
from datetime import datetime, timedelta

from jobhunt.adapters import workday as wd
from jobhunt.adapters.base import CompanyRef
from jobhunt.crawl.polite import CachedResponse

HOST = "acme.wd1.myworkdayjobs.com"
BASE = f"https://{HOST}/wday/cxs/acme/Careers"
FACETS = [{"facetParameter": "locationCountry", "values": [{"descriptor": "India", "id": "IN1"}]}]
POSTINGS = [
    {"title": "SDE", "externalPath": "/job/Bangalore-India/SDE_R100-1", "locationsText": "Bangalore",
     "postedOn": "Posted Today"},
    {"title": "PM", "externalPath": "/job/Austin-TX/PM_R200", "locationsText": "Austin, TX",
     "postedOn": "Posted 10 Days Ago"},
    {"title": "SRE", "externalPath": "/job/Pune/SRE_JR300", "locationsText": "2 Locations",
     "postedOn": "Posted 30+ Days Ago"},
]  # fmt: skip


def _resp(url, status, body=None):
    return CachedResponse(url=url, status_code=status, headers={}, text=json.dumps(body or {}))


class FakeClient:
    def __init__(self, filter_status=422, detail_status=200):
        self.filter_status = filter_status
        self.detail_status = detail_status
        self.details: list[str] = []

    async def post(self, url, json_body=None, **kw):
        if json_body["appliedFacets"]:
            return _resp(url, self.filter_status)
        if json_body["offset"] == 0:
            return _resp(url, 200, {"total": 3, "facets": FACETS, "jobPostings": POSTINGS})
        return _resp(url, 200, {"total": 3, "jobPostings": []})

    async def get(self, url, detail=False, **kw):
        self.details.append(url)
        if self.detail_status != 200:
            return _resp(url, self.detail_status)
        return _resp(url, 200, {"jobPostingInfo": {"jobReqId": "FROM-DETAIL"}})


def _run(client, **hints):
    ref = CompanyRef(name="Acme", slug="acme", platform="Workday",
                     board_token=f"{HOST}|acme|Careers", **hints)  # fmt: skip
    adapter = wd.WorkdayAdapter()
    return adapter, asyncio.run(adapter.fetch_jobs(ref, client))


def test_req_id_from_listing():
    assert wd._req_id({"externalPath": "/job/X/Title_R52851-1"}) == "R52851"
    assert wd._req_id({"externalPath": "/job/X/Title_REQ-026034-1"}) == "REQ-026034"
    assert wd._req_id({"externalPath": "/job/X/Title_JR356805"}) == "JR356805"
    # bulletFields wins when the URL ends with it (ids that themselves end in -<digits>)
    assert wd._req_id({"externalPath": "/job/X/Analyst_R-10399092",
                       "bulletFields": ["R-10399092"]}) == "R-10399092"  # fmt: skip
    assert wd._req_id({"externalPath": "/job/X/Lead_R26_3776-1",
                       "bulletFields": ["R26_3776"]}) == "R26_3776"  # fmt: skip
    assert wd._req_id({"externalPath": "/job/X/Architect_SR-48598"}) == "SR-48598"


def test_posted_age_and_window():
    age = wd._posted_age_days
    assert [age({"postedOn": t}) for t in ("Posted Today", "Posted Yesterday",
            "Posted 3 Days Ago", "Posted 30+ Days Ago", "")] == [0, 1, 3, 31, None]  # fmt: skip
    now = datetime(2026, 12, 1)
    assert wd.detail_window(None, now) is None  # first run: everything
    assert wd.detail_window(now - timedelta(days=2), now) == 7
    assert wd.detail_window(now - timedelta(days=12), now) == 30


def test_incremental_skips_known_and_old(monkeypatch):
    monkeypatch.setattr(wd, "load_user_config", lambda: {"scrape": {"countries": []}})
    client = FakeClient()
    client.post = lambda url, json_body=None, **kw: _ok(url)  # type: ignore[method-assign]
    # last OK run 2 days ago -> 7-day window; R100 already stored, PM 10 days old, SRE 30+
    adapter, raws = _run(client, last_success_at=datetime.now() - timedelta(days=2),
                         known_ids=frozenset({"R100"}))  # fmt: skip
    assert client.details == []
    assert all(r.listing_only for r in raws)
    assert "1 already stored, 2 older than 7 days" in adapter.last_note
    # last OK run 12 days ago -> 30-day window: PM gets its detail, SRE (30+) doesn't
    client.details.clear()
    adapter, raws = _run(client, last_success_at=datetime.now() - timedelta(days=12),
                         known_ids=frozenset({"R100"}))  # fmt: skip
    assert [u.rsplit("/", 1)[-1] for u in client.details] == ["PM_R200"]


def test_rejected_filter_falls_back_to_local_matching(monkeypatch):
    monkeypatch.setattr(wd, "load_user_config", lambda: {"scrape": {"countries": ["India"]}})
    adapter, raws = _run(FakeClient(filter_status=422))
    titles = {r.listing["title"] for r in raws}
    assert titles == {"SDE", "SRE"}  # Austin dropped; "2 Locations" kept for the detail to decide
    assert "filter rejected (HTTP 422)" in adapter.last_note


def test_detail_429_keeps_listing(monkeypatch):
    monkeypatch.setattr(wd, "load_user_config", lambda: {"scrape": {"countries": ["India"]}})
    client = FakeClient(filter_status=200, detail_status=429)
    # the filtered request returns the same postings here; only the detail behaviour matters
    client.post = lambda url, json_body=None, **kw: _ok(url)  # type: ignore[method-assign]
    adapter, raws = _run(client)
    assert len(client.details) == 1  # stopped after the first 429
    assert [r.source_id for r in raws] == ["R100", "R200", "JR300"]
    assert all(r.detail is None for r in raws)
    assert "without details (HTTP 429)" in adapter.last_note


async def _ok(url):
    return _resp(url, 200, {"total": 3, "facets": FACETS, "jobPostings": POSTINGS})
