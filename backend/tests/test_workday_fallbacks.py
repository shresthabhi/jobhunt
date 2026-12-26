"""Workday: a rejected country filter (HTTP 422) falls back to no filter plus local location
matching, and a 429 on detail requests keeps the listing instead of failing the company."""

import asyncio
import json
from datetime import date, datetime, timedelta

import pytest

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


@pytest.fixture(autouse=True)
def isolated_host_state(monkeypatch, tmp_path):
    monkeypatch.setattr(wd.cooldowns, "active", lambda: {})
    monkeypatch.setattr(wd, "_filters_path", lambda: tmp_path / "workday_filters.json")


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


def test_seven_day_window_on_first_run_uses_cached_page_date(monkeypatch):
    monkeypatch.setattr(wd, "load_user_config", lambda: {"scrape": {"workday_detail_days": 7}})
    monkeypatch.setattr(wd, "utcnow", lambda: datetime(2026, 12, 1))
    postings = [
        {"title": age, "externalPath": f"/job/X/Engineer_R{i}", "postedOn": age}
        for i, age in enumerate(
            ("Posted 6 Days Ago", "Posted 7 Days Ago", "Posted 30+ Days Ago", "Unknown")
        )
    ]

    class CachedClient(FakeClient):
        async def post(self, url, **kw):
            return CachedResponse(
                url=url,
                status_code=200,
                headers={"date": "Mon, 30 Nov 2026 18:30:00 GMT"},
                text=json.dumps({"total": 4, "jobPostings": postings}),
                from_cache=True,
            )

        async def get(self, url, **kw):
            self.details.append(url.rsplit("_", 1)[-1])
            return _resp(url, 200, {"jobPostingInfo": {"startDate": "2026-11-25"}})

    client = CachedClient()
    adapter, raws = _run(client)
    assert client.details == ["R0", "R3"]
    assert len(raws) == 4 and not adapter.partial
    raws.sort(key=lambda r: r.source_id)  # jobs come back newest first, not in list order
    assert [r.listing_posted_date for r in raws] == [
        date(2026, 11, 24), date(2026, 11, 23), None, None
    ]  # fmt: skip
    ref = CompanyRef(name="Acme", slug="acme")
    assert adapter.normalize(raws[0], ref).posted_date == date(2026, 11, 25)
    assert adapter.normalize(raws[1], ref).posted_date == date(2026, 11, 23)
    assert adapter.normalize(raws[2], ref).posted_date is None


@pytest.mark.parametrize("status", [429, 503, 200])
def test_paging_failure_keeps_listings_and_skips_details(monkeypatch, status):
    monkeypatch.setattr(wd, "load_user_config", lambda: {"scrape": {"workday_detail_days": 7}})
    monkeypatch.setattr(wd, "PAGE", 2)

    class PagingClient(FakeClient):
        async def post(self, url, json_body=None, **kw):
            if json_body["offset"] == 0:
                return _resp(url, 200, {"total": 3, "jobPostings": POSTINGS[:2]})
            return _resp(url, status)  # a 200 with missing listing fields is also a failed page

    client = PagingClient()
    adapter, raws = _run(client)
    assert adapter.partial
    assert client.details == []
    assert raws[0].listing_posted_date is not None
    assert "stopped paging at 2/3" in adapter.last_note


def test_recent_listing_after_old_page_is_kept(monkeypatch):
    monkeypatch.setattr(wd, "load_user_config", lambda: {"scrape": {"workday_detail_days": 7}})
    monkeypatch.setattr(wd, "PAGE", 2)

    class UnsortedClient(FakeClient):
        async def post(self, url, json_body=None, **kw):
            if json_body["offset"] == 0:
                return _resp(url, 200, {"total": 3, "jobPostings": POSTINGS[1:]})
            return _resp(url, 200, {"total": 0, "jobPostings": POSTINGS[:1]})

    client = UnsortedClient()
    adapter, raws = _run(client)
    assert not adapter.partial and len(raws) == 3
    assert client.details == [f"{BASE}{POSTINGS[0]['externalPath']}"]


@pytest.mark.parametrize("recheck", ["stable", "shifted", "throttled"])
def test_resumed_listing_validates_cached_pages(monkeypatch, recheck):
    monkeypatch.setattr(wd, "load_user_config", lambda: {"scrape": {"workday_detail_days": 7}})
    monkeypatch.setattr(wd, "PAGE", 2)

    class ResumeClient(FakeClient):
        discarded = []

        async def post(self, url, json_body=None, *, use_cache, retry_on_throttle):
            assert not retry_on_throttle
            if json_body["offset"] == 2:
                return _resp(url, 200, {"total": 3, "jobPostings": POSTINGS[2:]})
            batch = POSTINGS[:2]
            if not use_cache and recheck == "throttled":
                return _resp(url, 429)
            if not use_cache and recheck == "shifted":
                batch = POSTINGS[1:]
            result = _resp(url, 200, {"total": 3, "jobPostings": batch})
            result.from_cache = use_cache
            return result

        def discard_cached_post(self, url, body):
            self.discarded.append(body["offset"])

    client = ResumeClient()
    adapter, raws = _run(client)
    assert len(raws) == 3
    assert adapter.partial == (recheck != "stable")
    assert (wd.PAGING_RETRY_NOTE in adapter.last_note) == adapter.partial
    assert set(client.discarded) == {"stable": set(), "shifted": {0, 2}, "throttled": {2}}[recheck]


async def _ok(url):
    return _resp(url, 200, {"total": 3, "facets": FACETS, "jobPostings": POSTINGS})


AGES = {"R1": "Posted 20 Days Ago", "R2": "Posted 3 Days Ago", "R3": "Posted 30+ Days Ago",
        "R4": "Unknown", "R5": "Posted Today", "R6": "Posted 12 Days Ago"}  # fmt: skip


def _asked(monkeypatch, scrape, last_ok_days_ago, stop_after=None):
    """The jobs whose pages were opened, in order, and the jobs returned."""
    now = datetime(2026, 12, 26, 12)
    monkeypatch.setattr(wd, "load_user_config", lambda: {"scrape": scrape})
    monkeypatch.setattr(wd, "utcnow", lambda: now)
    postings = [{"title": j, "externalPath": f"/job/X/T_{j}", "postedOn": a}
                for j, a in AGES.items()]  # fmt: skip

    class Client(FakeClient):
        async def post(self, url, **kw):
            return _resp(url, 200, {"total": len(postings), "jobPostings": postings})

        async def get(self, url, **kw):
            self.details.append(url.rsplit("_", 1)[-1])
            if stop_after is not None and len(self.details) > stop_after:
                return _resp(url, 429)
            return _resp(url, 200, {"jobPostingInfo": {"jobDescription": "<p>Text</p>"}})

    client = Client()
    last_ok = None if last_ok_days_ago is None else now - timedelta(days=last_ok_days_ago)
    _, raws = _run(client, last_success_at=last_ok)
    return client.details, raws


@pytest.mark.parametrize(
    ("days", "last_ok_days_ago", "asked"),
    [
        (None, 1, ["R5", "R2", "R4"]),  # normal day: 7 days, plus unknown ages
        (None, 14, ["R5", "R2", "R6", "R1", "R4"]),  # after a gap: 30 days
        (None, None, ["R5", "R2", "R6", "R1", "R3", "R4"]),  # first scrape: everything
        (7, 14, ["R5", "R2", "R4"]),  # a number is used as it is
    ],
)
def test_null_window_catches_up_after_a_gap_newest_first(
    monkeypatch, days, last_ok_days_ago, asked
):
    got, raws = _asked(monkeypatch, {"workday_detail_days": days}, last_ok_days_ago)
    assert got == asked
    assert {r.source_id for r in raws} == set(AGES)


def test_older_jobs_are_caught_up_newest_first(monkeypatch):
    got, _ = _asked(monkeypatch, {"workday_catch_up_per_run": 2}, 1)
    assert got == ["R5", "R2", "R4", "R6", "R1"]


def test_a_stop_leaves_the_oldest_jobs_without_text(monkeypatch):
    got, raws = _asked(monkeypatch, {}, 14, stop_after=2)
    assert got == ["R5", "R2", "R6"]
    assert {r.source_id for r in raws if r.detail} == {"R5", "R2"} and len(raws) == len(AGES)
