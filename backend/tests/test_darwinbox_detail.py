"""Darwinbox job pages whose detail reply has a list where the job object should be (Aragen)."""

import asyncio
import json

import pytest

from jobhunt.adapters.base import CompanyRef
from jobhunt.adapters.darwinbox import DarwinboxAdapter
from jobhunt.crawl.polite import CachedResponse


@pytest.mark.parametrize("job, expected", [([], None), ({"jd": "Text"}, {"jd": "Text"})])
def test_detail_that_is_not_an_object_keeps_the_listing(job, expected):
    headers = {"content-type": "application/json"}

    class Client:
        async def post(self, url, **_):
            body = json.dumps({"data": [{"id": "a1", "title": "Chemist"}]})
            return CachedResponse(url, 200, headers, body)

        async def get(self, url, **_):
            return CachedResponse(url, 200, headers, json.dumps({"message": {"job": job}}))

    company = CompanyRef(
        name="Example", slug="example", platform="Darwinbox", board_token="example.darwinbox.in"
    )
    jobs = asyncio.run(DarwinboxAdapter().fetch_jobs(company, Client()))
    assert [(raw.source_id, raw.detail) for raw in jobs] == [("a1", expected)]


def test_refused_job_pages_are_not_asked_for_again():
    asked = []

    class Client:
        async def post(self, url, **_):
            body = json.dumps({"data": [{"id": "a1"}, {"id": "a2"}, {"id": "a3"}]})
            return CachedResponse(url, 200, {"content-type": "application/json"}, body)

        async def get(self, url, **_):
            asked.append(url)
            return CachedResponse(url, 403, {}, "<html>")

    company = CompanyRef(
        name="Example", slug="example", platform="Darwinbox", board_token="example.darwinbox.in"
    )
    adapter = DarwinboxAdapter()
    jobs = asyncio.run(adapter.fetch_jobs(company, Client()))
    assert len(jobs) == 3 and len(asked) == 1
    assert "descriptions are missing" in adapter.last_note
