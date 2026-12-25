"""TurboHire: jobs are read from inside the public careers page, without staff details."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import date

import pytest

from jobhunt.adapters.base import AdapterError, CompanyRef, finalize_job
from jobhunt.adapters.turbohire import TurboHireAdapter

ORG = "4ae530fb-afba-4926-bdf9-9040b0e8774c"


def _item(jid, **extra):
    return {
        "JobId": jid,
        "JobIdObfuscated": f"tkn-{jid}",
        "JobTitle": "Tax Manager",
        "Department": "Finance",
        "PublishedDate": "2026-12-21T08:29:05.872425Z",
        "ExpiryDates": {"CAREERPAGE": "2026-12-31T18:29:00Z"},
        "Location": json.dumps([{"Address": "Pune, Maharashtra, India, (Site)"}]),
        "Experience": {"MinExp": 2, "MaxExp": 4},
        "JobDescV2": "<p>cut",
        "CreatedByEmail": "staff@example.com",
        **extra,
    }


DETAIL = {
    "JobDescription": "<p>File returns</p>",
    "RolesAndResponsibilities": "<p>Run audits</p>",
    "JobHiringManagerEmail": "boss@example.com",
}


def _fetch(monkeypatch, replies, token=f"acme|{ORG}", **ref):
    asked, opened = [], []

    class Session:
        async def ask(self, path, body=None):
            asked.append(path)
            return next(r for start, r in replies.items() if path.startswith(start))

    @asynccontextmanager
    async def session(self, client, url):
        opened.append(url)
        yield Session()

    monkeypatch.setattr(TurboHireAdapter, "_session", session)
    company = CompanyRef(
        name="Acme", slug="acme", platform="TurboHire", board_token=token, **ref
    )  # fmt: skip
    adapter = TurboHireAdapter()
    assert adapter.can_handle(company)
    raws = asyncio.run(adapter.fetch_jobs(company, None))
    jobs = [finalize_job(adapter.normalize(r, company)) for r in raws]
    return adapter, raws, jobs, asked, opened


def _list(*items, total=None):
    return (200, {"Total": len(items) if total is None else total, "Result": list(items)})


def test_reads_full_text_and_keeps_no_staff_details(monkeypatch):
    replies = {"/api/careerpagev2/filteredjobs": _list(_item("j1")),
               "/api/referraljobs": (200, DETAIL)}  # fmt: skip
    adapter, raws, [job], _, opened = _fetch(monkeypatch, replies)
    assert opened == [f"https://acme.turbohire.co/dashboardv2?orgId={ORG}&type=0"]
    assert "@example.com" not in raws[0].model_dump_json()
    assert "File returns" in job.description_text and "Run audits" in job.description_text
    assert (job.city, job.country, job.posted_date) == ("Pune", "India", date(2026, 12, 21))
    assert (job.experience_min_years, job.experience_max_years) == (2, 4)
    assert job.source_url == "https://acme.turbohire.co/job/publicjobs/j1"
    assert not adapter.partial


def test_known_jobs_cost_no_request_and_short_list_is_partial(monkeypatch):
    replies = {"/api/careerpagev2/filteredjobs": _list(_item("j1"), total=2)}
    adapter, raws, _, asked, _ = _fetch(monkeypatch, replies, known_ids=frozenset({"j1"}))
    assert raws[0].listing_only and len(asked) == 1
    assert adapter.partial


def test_placeholders_are_not_taken_as_facts(monkeypatch):
    item = _item("j1", Experience={"MinExp": 0, "MaxExp": 0},
                 Location=json.dumps([{"Address": "Head Office"}]))  # fmt: skip
    replies = {"/api/careerpagev2/filteredjobs": _list(item),
               "/api/referraljobs": (200, {"JobDescription": "<p>NA</p>"})}  # fmt: skip
    _, _, [job], _, _ = _fetch(monkeypatch, replies, default_country="India")
    assert job.description_text is None and job.experience_min_years is None
    assert job.country == "India"


def test_org_is_looked_up_by_name_and_unpublished_pages_are_left_alone(monkeypatch):
    replies = {"/api/publicorganizations": (200, {"OrgID": ORG, "IsCareerPagePublished": True}),
               "/api/careerpagev2/filteredjobs": _list()}  # fmt: skip
    adapter, raws, *_ = _fetch(monkeypatch, replies, token="acme")
    assert raws == [] and not adapter.partial
    replies["/api/publicorganizations"] = (200, {"OrgID": ORG, "IsCareerPagePublished": False})
    with pytest.raises(AdapterError, match="not published"):
        _fetch(monkeypatch, replies, token="acme")


def test_refused_list_is_an_error_not_an_empty_board(monkeypatch):
    with pytest.raises(AdapterError, match="HTTP 401"):
        _fetch(monkeypatch, {"/api/careerpagev2/filteredjobs": (401, None)})
