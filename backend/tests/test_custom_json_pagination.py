import asyncio
import json

import pytest

from jobhunt.adapters import custom_json
from jobhunt.adapters.base import CompanyRef
from jobhunt.crawl.polite import CachedResponse


def test_whole_value_template_keeps_numeric_page_number():
    template = {"variables": {"page": "{page}", "label": "page {page}"}}

    assert custom_json._fill(template, {"page": 2}) == {"variables": {"page": 2, "label": "page 2"}}


def test_source_record_count_can_differ_from_unique_requisitions(monkeypatch):
    config = {
        "request": {"url": "https://jobs.example/?page={page}"},
        "pagination": {"kind": "page", "size": 1, "total_path": "total", "count_id_path": "id"},
        "items_path": "jobs",
        "fields": {"job_id": "requisition"},
    }
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)
    calls = []

    class Client:
        async def get(self, url, **_):
            calls.append(url)
            page = int(url.rsplit("=", 1)[1])
            requisition = "A" if page < 3 else "B"
            data = {"total": 3, "jobs": [{"id": page, "requisition": requisition}]}
            return CachedResponse(url, 200, {}, json.dumps(data))

    adapter = custom_json.CustomJsonAdapter()
    company = CompanyRef(name="Example", slug="example")
    jobs = asyncio.run(adapter.fetch_jobs(company, Client()))

    assert calls == [f"https://jobs.example/?page={page}" for page in (1, 2, 3)]
    assert [job.source_id for job in jobs] == ["A", "B"]
    assert not adapter.partial


def test_employer_filter_reconciles_marketplace_total_before_filtering(monkeypatch):
    config = {
        "request": {"url": "https://jobs.example/?page={page}"},
        "pagination": {"kind": "page", "size": 1, "total_path": "total"},
        "items_path": "jobs",
        "fields": {"job_id": "id"},
        "item_filter": {"path": "organization.name", "equals": "Example"},
    }
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)

    class Client:
        async def get(self, url, **_):
            page = int(url.rsplit("=", 1)[1])
            org = "Other employer" if page == 1 else "Example"
            data = {"total": 2, "jobs": [{"id": page, "organization": {"name": org}}]}
            return CachedResponse(url, 200, {}, json.dumps(data))

    adapter = custom_json.CustomJsonAdapter()
    jobs = asyncio.run(adapter.fetch_jobs(CompanyRef(name="Example", slug="example"), Client()))
    assert [job.source_id for job in jobs] == ["2"]
    assert not adapter.partial


def test_category_aliases_and_open_jobs_without_advertised_total(monkeypatch):
    config = {
        "categories": {
            "url": "https://jobs.example/",
            "selector": "button[data-name]",
            "attribute": "data-name",
            "values": {"HR": "Human_Resources"},
        },
        "request": {"url": "https://jobs.example/{category}"},
        "items_path": "jobs",
        "fields": {"job_id": "id"},
        "item_filter": {"path": "status", "equals": "Open"},
    }
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)

    class Client:
        async def get_html(self, url):
            return CachedResponse(url, 200, {}, '<button data-name="HR"></button>')

        async def get(self, url, **_):
            assert url == "https://jobs.example/Human_Resources"
            data = {"jobs": [{"id": 1, "status": "Open"}, {"id": 2, "status": "Closed"}]}
            return CachedResponse(url, 200, {}, json.dumps(data))

    adapter = custom_json.CustomJsonAdapter()
    jobs = asyncio.run(adapter.fetch_jobs(CompanyRef(name="Example", slug="example"), Client()))
    assert [job.source_id for job in jobs] == ["1"]
    assert not adapter.partial


@pytest.mark.parametrize(
    ("second_page", "total", "complete"),
    [([3], 3, True), ([1, 2], 3, False), ([], 3, False), ([], None, False)],
)
def test_embedded_pages_must_reach_the_reported_total(monkeypatch, second_page, total, complete):
    config = {
        "embedded": {"url": "https://jobs.example/?page={page}", "marker": "<script>"},
        "pagination": {"kind": "page", "start": 0, "size": 2, "total_path": "count"},
        "items_path": "rows",
        "fields": {"job_id": "id"},
    }
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)

    class Client:
        calls = []

        async def get_html(self, url):
            self.calls.append(url)
            ids = [1, 2] if url.endswith("=0") else second_page
            data = {"count": total, "rows": [{"id": id_} for id_ in ids]}
            return CachedResponse(url, 200, {}, f"<script>{json.dumps(data)}</script>")

    company = CompanyRef(name="Example", slug="example")
    adapter = custom_json.CustomJsonAdapter()
    client = Client()
    jobs = asyncio.run(adapter.fetch_jobs(company, client))

    assert client.calls == ["https://jobs.example/?page=0", "https://jobs.example/?page=1"]
    assert [job.source_id for job in jobs] == (["1", "2", "3"] if complete else ["1", "2"])
    assert adapter.partial is not complete


@pytest.mark.parametrize("total", [2, 3])
def test_categories_reconcile_unique_jobs_and_decode_location(monkeypatch, total):
    config = {
        "categories": {
            "url": "https://jobs.example/",
            "selector": "[data-category]",
            "attribute": "data-category",
            "total_path": "total",
            "count_path": "count",
        },
        "request": {"url": "https://jobs.example/list?category={category}"},
        "items_path": "jobs",
        "fields": {
            "job_id": "id",
            "location": {"json": "locations", "path": "[*].address"},
        },
    }
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)

    class Client:
        calls = []

        async def get_html(self, url):
            return CachedResponse(
                url,
                200,
                {},
                '<p data-category="R&D"></p><p data-category="AI"></p><p data-category="HR"></p>',
            )

        async def get(self, url, **_):
            self.calls.append(url)
            ids = {"R%26D": [1, 2], "AI": [2], "HR": []}[url.rsplit("=", 1)[1]]
            jobs = [{"id": jid, "locations": '[{"address":"Pune, India"}]'} for jid in ids]
            data = {"count": len(ids), "total": total}
            if jobs:
                data["jobs"] = jobs
            return CachedResponse(url, 200, {}, json.dumps(data))

    company = CompanyRef(name="Example", slug="example")
    adapter = custom_json.CustomJsonAdapter()
    client = Client()
    jobs = asyncio.run(adapter.fetch_jobs(company, client))

    assert client.calls == [
        "https://jobs.example/list?category=R%26D",
        "https://jobs.example/list?category=AI",
        "https://jobs.example/list?category=HR",
    ]
    assert [job.source_id for job in jobs] == ["1", "2"]
    assert adapter.normalize(jobs[0], company).country == "India"
    assert adapter.partial is (total == 3)


def _fetch_text_list(monkeypatch, reply):
    config = {
        "request": {"url": "https://portal.example/openings"},
        "items_path": "d.obj1",
        "items_as_text": True,
        "fields": {"job_id": "ERFCode"},
    }
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)

    class Client:
        async def get(self, url, **_):
            return CachedResponse(url, 200, {}, json.dumps(reply))

    company = CompanyRef(name="Example", slug="example")
    return asyncio.run(custom_json.CustomJsonAdapter().fetch_jobs(company, Client()))


def test_list_sent_as_json_text_is_decoded(monkeypatch):
    """Workline portals put the whole list of openings in one JSON string."""
    jobs = _fetch_text_list(monkeypatch, {"d": {"obj1": json.dumps([{"ERFCode": 7}])}})
    assert [job.source_id for job in jobs] == ["7"]


def test_broken_json_text_fails_instead_of_reporting_no_jobs(monkeypatch):
    with pytest.raises(custom_json.AdapterError, match="not JSON text"):
        _fetch_text_list(monkeypatch, {"d": {"obj1": "<html>"}})


def test_dropped_fields_never_reach_the_stored_record(monkeypatch):
    """Concentrix: the feed carries recruiters' names and emails next to each job."""
    config = {
        "request": {"url": "https://jobs.example/list"},
        "items_path": "jobs",
        "drop_fields": ["staff", "team.lead"],
        "fields": {"job_id": "id"},
    }
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)
    reply = {
        "jobs": [
            {"id": 1, "staff": {"email": "a@example.com"}, "team": {"lead": "A", "name": "Ops"}},
            {"id": 2},
        ]
    }

    class Client:
        async def get(self, url, **_):
            return CachedResponse(url, 200, {}, json.dumps(reply))

    company = CompanyRef(name="Example", slug="example")
    jobs = asyncio.run(custom_json.CustomJsonAdapter().fetch_jobs(company, Client()))
    assert [job.listing for job in jobs] == [{"id": 1, "team": {"name": "Ops"}}, {"id": 2}]
