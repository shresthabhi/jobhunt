"""Skipping detail requests for jobs whose description is already stored.

For each adapter that reads a detail page per job, replay its recorded fixture twice, storing
the result each time like a real scrape:

  run 1: empty database -> every job is new and gets its detail page
  run 2: hints built from the database (scrape._incremental_hints) -> known jobs are returned
         as listing-only with the SAME job_id, no detail request is made for them, and storage
         sees every job as continuing: nothing new, nothing closed, descriptions kept.

See docs/cache-and-storage.md section 7 for why each adapter needs its own wiring.
"""

import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy import delete, select

from jobhunt import scrape
from jobhunt.adapters import workday
from jobhunt.adapters.base import CompanyRef, finalize_job
from jobhunt.adapters.registry import adapter_by_name
from jobhunt.crawl.recording import ReplayClient
from jobhunt.db import SessionLocal
from jobhunt.models import Company, ScrapeRun
from jobhunt.models import Job as JobRow
from jobhunt.storage import persist_company
from jobhunt.util import utcnow

FIXTURES = Path(__file__).parent / "fixtures"
EXTRA = Path(__file__).parent / "fixtures_extra"

# (adapter, recorded fixture) for every adapter that reads a detail page per job.
# darwinbox has no recorded fixture (never verified live), so it is covered by review only.
DETAIL_CASES = [
    *(
        (name, FIXTURES / name)
        for name in (
            "workday",
            "phenom",
            "eightfold",
            "oracle_hcm",
            "workable",
            "zoho_recruit",
            "peoplestrong",
            "ripplehire",
            "pyjamahr",
            "smartrecruiters",
            "successfactors",
            "generic_browser",  # Great Learning: job id read from the page, skip is by URL
            "html_cards",  # Shiprocket: card ids are URL hashes, detail pages fill descriptions
        )
    ),
    ("custom_json", EXTRA / "custom_json_detail"),  # MediBuddy: per-job detail endpoint
]


class CountingReplay(ReplayClient):
    """ReplayClient that remembers which requests were detail requests."""

    def __init__(self, fixture_dir: Path):
        super().__init__(fixture_dir)
        self.detail_urls: list[str] = []

    async def request(self, method, url, **kw):
        if kw.get("detail"):
            self.detail_urls.append(url)
        return await super().request(method, url, **kw)


def _company(name: str, slug: str) -> Company:
    """The fixture's company, with no stored jobs (other tests may share the name)."""
    with SessionLocal() as s:
        c = s.scalar(select(Company).where(Company.name == name))
        if c is None:
            c = Company(name=name, slug=slug)
            s.add(c)
        s.execute(delete(JobRow).where(JobRow.company_name == name))
        s.commit()
        s.refresh(c)
        s.expunge(c)
        return c


def _new_run() -> int:
    with SessionLocal() as s:
        r = ScrapeRun(kind="scrape", trigger="test", started_at=utcnow())
        s.add(r)
        s.commit()
        return r.id


def _scrape_once(name: str, fixture: Path, ref: CompanyRef, company_id: int):
    """fetch -> normalize -> persist, the same steps scrape.run_company takes."""
    adapter = type(adapter_by_name(name))()
    client = CountingReplay(fixture)
    raws = asyncio.run(adapter.fetch_jobs(ref, client))
    jobs = [finalize_job(adapter.normalize(r, ref)) for r in raws]
    res = persist_company(
        company_id, ref, jobs, raws, _new_run(), not getattr(adapter, "partial", False)
    )
    return adapter, client, raws, jobs, res


@pytest.mark.parametrize(("name", "fixture"), DETAIL_CASES, ids=lambda v: getattr(v, "name", v))
def test_second_run_skips_known_details(name, fixture, monkeypatch):
    if name == "workday":  # as in test_adapters: the fixture predates the 7-day detail window
        monkeypatch.setattr(
            workday, "load_user_config", lambda: {"scrape": {"countries": ["India"]}}
        )
        # other tests leave a host cool-down on disk, which would pause every detail request
        monkeypatch.setattr(workday.cooldowns, "active", lambda: {})
    expected = json.loads((fixture / "expected.json").read_text())
    base_ref = CompanyRef(**expected["company"])
    c = _company(base_ref.name, base_ref.slug)

    a1, client1, _, jobs1, res1 = _scrape_once(name, fixture, base_ref, c.id)
    assert res1.new == len({j.job_id for j in jobs1}) > 0
    assert client1.detail_urls, "run 1 should read detail pages"
    with SessionLocal() as s:
        stored = {
            r.job_id: r.description_text
            for r in s.scalars(select(JobRow).where(JobRow.company_name == c.name))
        }
    known = {jid for jid, desc in stored.items() if desc}
    assert known, "run 1 should have stored some descriptions"

    hints = scrape._incremental_hints(c, run_id=-1)
    assert hints["known_ids"] == known
    ref = base_ref.model_copy(update=hints)
    a2, client2, raws2, jobs2, res2 = _scrape_once(name, fixture, ref, c.id)

    # same jobs, same ids: nothing looks new or closed
    assert {j.job_id for j in jobs2} == {j.job_id for j in jobs1}
    assert (res2.new, res2.closed, res2.reactivated) == (0, 0, 0)
    assert res2.continuing == len(stored)
    assert getattr(a2, "partial", False) == getattr(a1, "partial", False)
    # known jobs came back listing-only and cost no detail request
    by_id = {j.job_id: r for j, r in zip(jobs2, raws2, strict=True)}
    assert all(by_id[jid].listing_only for jid in known)
    assert len(client2.detail_urls) <= len(client1.detail_urls) - len(known)
    # stored descriptions were kept
    with SessionLocal() as s:
        after = {
            r.job_id: r.description_text
            for r in s.scalars(select(JobRow).where(JobRow.company_name == c.name))
        }
    assert after == stored


def test_browser_skip_keeps_the_page_identifier_not_the_url_number(monkeypatch):
    """The generic_browser trap: the stored id came from the job page ("REQ-778"), the URL
    carries a different number (55120). A skipped job must come back as REQ-778, otherwise
    storage records a new job "55120" and closes REQ-778."""
    from jobhunt.adapters import generic_browser
    from jobhunt.crawl.polite import CachedResponse

    url = "https://careers.example.com/"
    config = {"list_url": url, "job_link_regex": r"/jobs/\d+$", "paging": {"next_click": ".n"}}
    monkeypatch.setattr(generic_browser, "load_config", lambda *_: config)

    async def click_through(_, client, board_url, paging, collect):
        collect(board_url, '<a href="/jobs/55120">Data engineer</a>')
        return 1, None

    monkeypatch.setattr(generic_browser.GenericBrowserAdapter, "_click_through", click_through)
    calls = []

    class Client:
        async def get_html(self, job_url, **_):
            calls.append(job_url)
            posting = {
                "@type": "JobPosting",
                "title": "Data engineer",
                "identifier": "REQ-778",
                "description": "<p>Pipelines</p>",
            }
            html = f'<script type="application/ld+json">{json.dumps(posting)}</script>'
            return CachedResponse(job_url, 200, {}, html)

    c = _company("Browser Skip Co", "browser-skip-co")
    base_ref = CompanyRef(name=c.name, slug=c.slug)

    def scrape_once(ref):
        adapter = generic_browser.GenericBrowserAdapter()
        raws = asyncio.run(adapter.fetch_jobs(ref, Client()))
        jobs = [finalize_job(adapter.normalize(r, ref)) for r in raws]
        return raws, jobs, persist_company(c.id, ref, jobs, raws, _new_run(), True)

    _, jobs1, res1 = scrape_once(base_ref)
    assert [j.job_id for j in jobs1] == ["REQ-778"] and res1.new == 1
    assert calls == [url + "jobs/55120"]

    hints = scrape._incremental_hints(c, run_id=-1)
    assert hints["known_urls"] == {url + "jobs/55120": "REQ-778"}
    raws2, jobs2, res2 = scrape_once(base_ref.model_copy(update=hints))
    assert calls == [url + "jobs/55120"], "known job must not be fetched again"
    assert raws2[0].listing_only and [j.job_id for j in jobs2] == ["REQ-778"]
    assert (res2.new, res2.closed, res2.continuing) == (0, 0, 1)
    with SessionLocal() as s:
        row = s.scalar(select(JobRow).where(JobRow.company_name == c.name))
        assert row.description_text == "Pipelines" and row.is_active


def test_smartrecruiters_keeps_known_jobs_after_a_429(monkeypatch):
    """A 429 used to end the page loop, losing every later job (known ones too). Known jobs
    need no request, so they are still returned; the run stays partial (job 2 is missing)."""
    from jobhunt.adapters.smartrecruiters import SmartRecruitersAdapter
    from jobhunt.crawl.polite import CachedResponse

    links = {str(i): f"https://jobs.smartrecruiters.com/Acme/{i}-job" for i in (1, 2, 3, 4)}
    adapter = SmartRecruitersAdapter()

    async def listing(company, client):
        adapter.last_note = ""
        return links

    monkeypatch.setattr(adapter, "_listing", listing)
    calls = []

    class Client:
        async def get_html(self, url, **_):
            calls.append(url)
            return CachedResponse(url, 429, {}, "")

    ref = CompanyRef(name="Acme", slug="acme", known_ids=frozenset({"1", "3", "4"}))
    raws = asyncio.run(adapter.fetch_jobs(ref, Client()))
    assert calls == [links["2"]]  # only the unknown job was requested
    assert [r.source_id for r in raws] == ["1", "3", "4"]
    assert all(r.listing_only for r in raws)
    assert adapter.partial  # job 2 could not be read: nothing may be closed this run


def test_company_outcome_is_recorded_and_served(no_run_history):
    """run_company's per-company counts reach company_runs and GET /runs/{id}."""
    from fastapi.testclient import TestClient

    from jobhunt import checkpoint
    from jobhunt.main import app

    c = _company("Outcome Co", "outcome-co")
    run_id = _new_run()
    checkpoint.record_company(run_id, {
        "company_name": c.name, "company_id": c.id, "adapter": "phenom", "status": "OK",
        "jobs_returned": 10, "new": 2, "continuing": 7, "reactivated": 1, "updated": 3,
        "closed": 4, "listing_only": 8, "complete": False,
        "closing_skipped": "adapter result marked partial",
        "duration_s": 1.5, "checked_at": utcnow().isoformat(),
    })  # fmt: skip
    body = TestClient(app).get(f"/runs/{run_id}").json()
    (row,) = body["companies"]
    assert row["company_name"] == c.name and row["complete"] is False
    assert (row["jobs_new"], row["jobs_continuing"], row["jobs_reactivated"]) == (2, 7, 1)
    assert (row["jobs_updated"], row["jobs_closed"], row["jobs_listing_only"]) == (3, 4, 8)
    assert row["closing_skipped"] == "adapter result marked partial"
