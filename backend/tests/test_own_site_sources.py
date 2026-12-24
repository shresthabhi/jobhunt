"""Companies read from their own careers sites after Workday started refusing us."""

import asyncio
import json
from datetime import date

import pytest

from jobhunt.adapters import custom_json, eightfold
from jobhunt.adapters.base import CompanyRef, RawJob
from jobhunt.adapters.registry import adapter_for
from jobhunt.adapters.runner import overrides
from jobhunt.crawl.polite import CachedResponse

TODAY = date(2026, 12, 24)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Posted within last 24 hours", TODAY),
        ("Posted 7 days ago", date(2026, 12, 17)),
        ("Posted 1 day ago", date(2026, 12, 23)),
        ("Posted more than 1 month ago", None),
        ("Reposted soon", None),
    ],
)
def test_posted_ago_never_guesses(text, expected):
    assert custom_json._posted_ago(text, TODAY) == expected


def _ids(token, positions):
    company = CompanyRef(name="X", slug="x", platform="Eightfold", board_token=token)
    return eightfold._job_ids(positions, company)


def test_eightfold_requisition_ids_are_opt_in_and_stay_unique():
    positions = {"20": {"displayJobId": "JR1"}, "3": {"displayJobId": "JR1"}, "40": {}}

    assert _ids("h|d", positions) == {"20": "20", "3": "3", "40": "40"}
    # the repeated number goes to the lowest position id whatever order the site lists them in
    expected = {"3": "JR1", "20": "20", "40": "40"}
    assert _ids("h|d|requisition", positions) == expected
    assert _ids("h|d|requisition", dict(reversed(positions.items()))) == expected


@pytest.mark.parametrize(
    ("name", "slug", "adapter"),
    [
        ("Accenture", "accenture", "custom_json"),
        ("Deutsche Bank", "deutsche-bank", "custom_json"),
        ("Micron Technology", "micron-technology", "eightfold"),
        ("NVIDIA", "nvidia", "eightfold"),
        ("Applied Materials", "applied-materials", "eightfold"),
        ("Hewlett Packard Enterprise", "hewlett-packard-enterprise", "phenom"),
        ("Thermo Fisher Scientific", "thermo-fisher-scientific", "phenom"),
        ("State Street", "state-street", "phenom"),
    ],
)
def test_moved_companies_no_longer_use_workday(name, slug, adapter):
    o = overrides()[name]
    ref = CompanyRef(
        name=name,
        slug=slug,
        platform=o["platform"],
        board_token=o["board_token"],
        careers_url=o["careers_url"],
    )
    assert adapter_for(ref).name == adapter


def test_accenture_pages_past_its_capped_total():
    starts = []

    class Client:
        async def request(self, method, url, form, headers=None):
            starts.append(int(form["startIndex"]))
            n = 100 if starts[-1] < 10_100 else 5
            data = [{"requisitionId": f"A{starts[-1] + i}"} for i in range(n)]
            return CachedResponse(
                url, 200, {}, json.dumps({"data": data, "totalHits": {"total": 10_000}})
            )

    adapter = custom_json.CustomJsonAdapter()
    company = CompanyRef(name="Accenture", slug="accenture", known_ids=frozenset({"A7"}))
    jobs = asyncio.run(adapter.fetch_jobs(company, Client()))

    assert starts[-1] == 10_100
    assert len(jobs) == 10_105
    assert adapter.partial is False
    # the relative date label changes daily, so a stored job must not be rewritten every run
    assert [j.source_id for j in jobs if j.listing_only] == ["A7"]


def test_deutsche_bank_keeps_the_workday_requisition_as_job_id():
    uri = "https://db.wd3.myworkdayjobs.com/DBWebsite/job/Mumbai/Apprentice_R0357981-1/apply"
    item = {
        "MatchedObjectId": "65090",
        "MatchedObjectDescriptor": {
            "PositionTitle": "Apprentice",
            "ApplyURI": [uri],
            "PositionLocation": [{"CityName": "Mumbai", "CountryName": "India"}],
            "PublicationStartDate": "2026-07-30",
        },
    }
    urls = []

    class Client:
        async def get(self, url, **_):
            urls.append(url)
            body = (
                {"html": "<p>Role</p>"}
                if "jobhtml" in url
                else {"SearchResult": {"SearchResultCountAll": 1, "SearchResultItems": [item]}}
            )
            return CachedResponse(url, 200, {}, json.dumps(body))

    company = CompanyRef(name="Deutsche Bank", slug="deutsche-bank")
    adapter = custom_json.CustomJsonAdapter()
    [raw] = asyncio.run(adapter.fetch_jobs(company, Client()))
    job = adapter.normalize(RawJob(**raw.model_dump()), company)

    assert '"FirstItem":1,' in urls[0]
    assert (job.job_id, job.city, job.country) == ("R0357981", "Mumbai", "India")
    assert (job.posted_date, job.description_text) == (date(2026, 7, 30), "Role")
