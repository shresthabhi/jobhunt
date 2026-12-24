"""Every adapter runs against recorded real responses (tests/fixtures/<adapter>/), no network.

Re-record with: uv run python -m jobhunt.adapters.record_fixture <adapter> "<Company>"
"""

import asyncio
import json
from pathlib import Path

import pytest

from jobhunt.adapters import workday
from jobhunt.adapters.base import CompanyRef, Job, finalize_job
from jobhunt.adapters.registry import ADAPTERS, adapter_by_name
from jobhunt.adapters.smartrecruiters import SmartRecruitersAdapter
from jobhunt.crawl.polite import CachedResponse
from jobhunt.crawl.recording import ReplayClient

FIXTURES = Path(__file__).parent / "fixtures"
RECORDED = sorted(p.name for p in FIXTURES.iterdir() if (p / "expected.json").exists())


def _with_new_fields(recorded: dict) -> dict:
    """A recording made before a field was added to Job: the field's default is expected."""
    return Job(**recorded).model_dump(mode="json")


def _run(name: str):
    expected = json.loads((FIXTURES / name / "expected.json").read_text())
    ref = CompanyRef(**expected["company"])
    adapter = adapter_by_name(name)
    client = ReplayClient(FIXTURES / name)
    raws = asyncio.run(adapter.fetch_jobs(ref, client))
    jobs = [finalize_job(adapter.normalize(r, ref)) for r in raws]
    return expected, adapter, ref, client, jobs


def test_every_adapter_has_a_fixture():
    # An adapter may only lack a fixture if it states why it couldn't be recorded live.
    missing = {a.name for a in ADAPTERS if not getattr(a, "unverified_reason", None)} - set(
        RECORDED
    )
    assert not missing, f"adapters without recorded fixtures: {missing}"


@pytest.mark.parametrize("name", RECORDED)
def test_adapter_replays_fixture(name, monkeypatch):
    if name == "workday":
        # The recorded full-board crawl predates the configured seven-day detail budget.
        monkeypatch.setattr(
            workday, "load_user_config", lambda: {"scrape": {"countries": ["India"]}}
        )
    expected, adapter, ref, client, jobs = _run(name)
    if name == "smartrecruiters":
        # This capture predates pagination. The replay must retain its first page as partial.
        assert client.missed == [
            "GET https://careers.smartrecruiters.com/Nagarro1/api/groups?page=1"
        ]
        assert adapter.partial
    else:
        assert client.missed == [], f"unrecorded requests: {client.missed[:3]}"
    assert adapter.can_handle(ref)
    assert len(jobs) == expected["job_count"] > 0
    assert jobs[0].model_dump(mode="json") == _with_new_fields(expected["first_job"])


@pytest.mark.parametrize("status", [200, 503])
def test_smartrecruiters_reconciles_location_pages_and_show_more(status):
    host = "https://careers.smartrecruiters.com"
    board = f"{host}/Acme/india"

    def link(jid):
        return f'<a href="https://jobs.smartrecruiters.com/Acme/{jid}-job">Job {jid}</a>'

    first_group = f'<section class="js-group" data-qty="1">{link(1)}</section>'
    group_page = (
        f'<section class="js-group" data-qty="2">{link(2)}'
        '<a class="js-more" data-more="/Acme/india/api/more" data-type="location" '
        'data-value="Pune%2C%20IN">Show more</a></section>'
    )
    pages = {
        board: (
            200,
            '<div class="js-openings-load" data-groups-pages="2" '
            f'data-more="/Acme/india/api/groups">{first_group}</div>',
        ),
        f"{board}/api/groups?page=1": (200, group_page),
        f"{board}/api/more?type=location&value=Pune%2C%20IN&page=1": (status, link(3)),
    }

    class Client:
        async def get_html(self, url, **kwargs):
            code, body = pages[url]
            return CachedResponse(url, code, {}, body)

    ref = CompanyRef(name="Acme", slug="acme", platform="SmartRecruiters",
                     board_token="Acme", careers_url=board)  # fmt: skip
    adapter = SmartRecruitersAdapter()
    links = asyncio.run(adapter._listing(ref, Client()))
    assert list(links) == (["1", "2", "3"] if status == 200 else ["1", "2"])
    assert "3 advertised" in adapter.last_note
    assert adapter.partial == (status == 503)


@pytest.mark.parametrize("name", RECORDED)
def test_adapter_output_is_sane(name):
    _, _, ref, _, jobs = _run(name)
    ids = [j.job_id for j in jobs]
    assert all(ids) and len(set(ids)) == len(ids), "job ids must be present and unique"
    for j in jobs:
        assert j.company_name == ref.name
        assert j.role_title, f"missing title for {j.job_id}"
        assert j.source_url
        if j.salary_min is not None:  # salary only when the source states one
            assert j.salary_raw or j.salary_currency
        if j.experience_min_years is not None:
            assert j.experience_raw


EXTRA = Path(__file__).parent / "fixtures_extra"


@pytest.mark.parametrize("name", sorted(p.name for p in EXTRA.iterdir() if p.is_dir()))
def test_custom_json_mode_fixtures(name):
    """Extra custom_json modes, each recorded from a real site:
    embedded (Next.js payload, Upstox), angular (Angular serverApp-state, ideaForge),
    detail (per-job detail requests, MediBuddy)."""
    d = EXTRA / name
    expected = json.loads((d / "expected.json").read_text())
    ref = CompanyRef(**expected["company"])
    adapter = adapter_by_name("custom_json")
    client = ReplayClient(d)
    raws = asyncio.run(adapter.fetch_jobs(ref, client))
    jobs = [finalize_job(adapter.normalize(r, ref)) for r in raws]
    assert client.missed == []
    assert len(jobs) == expected["job_count"] > 0
    assert jobs[0].model_dump(mode="json") == _with_new_fields(expected["first_job"])
    assert len({j.job_id for j in jobs}) == len(jobs)
    assert all((j.experience_min_years is None) or j.experience_raw for j in jobs)
    if name == "custom_json_detail":  # full descriptions came from the detail endpoint
        assert sum(1 for j in jobs if j.description_html) > len(jobs) // 2
        assert not any((j.description_text or "").strip().upper() == "NA" for j in jobs)


def test_html_cards_pick_options():
    from selectolax.lexbor import LexborHTMLParser

    from jobhunt.adapters.html_cards import _pick

    tree = LexborHTMLParser(
        '<div class="tab-pane" id="deeplearning"><div class="job">'
        '<p><img src="/i/location-icon.png"><span>Bengaluru</span></p>'
        "<h5>Engineer <b>New</b></h5></div></div>"
    )
    card = tree.css_first("div.job")
    labels = {"deeplearning": "Deep Learning"}
    assert (
        _pick(card, {"ancestor": "div.tab-pane", "attr": "id", "map": labels}, "")
        == "Deep Learning"
    )
    assert (
        _pick(card, {"ancestor": "div.tab-pane", "attr": "id", "map": {}}, "") is None
    )  # unmapped
    assert _pick(card, {"css": "img[src*='location-icon']", "parent_text": True}, "") == "Bengaluru"
    assert _pick(card, {"css": "h5", "own_text": True}, "") == "Engineer"
    table = LexborHTMLParser("<table><tr><td>Job Title</td><td>Engineer</td></tr></table>")
    assert _pick(table.css_first("table"), {"css": "td", "label": "Job Title"}, "") == "Engineer"


@pytest.mark.parametrize("repeat_page", [False, True])
def test_html_cards_follows_explicit_next_page(monkeypatch, repeat_page):
    from jobhunt.adapters import html_cards
    from jobhunt.crawl.polite import CachedResponse

    url = "https://careers.example.com/jobs"
    config = {
        "list_url": url,
        "card": "article",
        "fields": {"job_id": {"attr": "id"}, "role_title": "h3"},
        "paging": {"url": url + "?page={page}", "next_selector": ".next"},
    }
    monkeypatch.setattr(html_cards, "load_config", lambda *_: config)
    calls = []

    class Client:
        async def get_html(self, page_url):
            calls.append(page_url)
            first_page = page_url == url
            job_id = "1" if first_page or repeat_page else "2"
            next_link = '<a class="next">Next</a>' if first_page else ""
            html = f'<article id="{job_id}"><h3>Engineer</h3></article>{next_link}'
            return CachedResponse(page_url, 200, {}, html)

    adapter = html_cards.HtmlCardsAdapter()
    company = CompanyRef(name="Example", slug="example")
    jobs = asyncio.run(adapter.fetch_jobs(company, Client()))

    assert calls == [url, url + "?page=2"]
    assert [job.source_id for job in jobs] == (["1"] if repeat_page else ["1", "2"])
    assert adapter.partial is repeat_page


def test_html_cards_resolves_links_on_rendered_board(monkeypatch):
    from jobhunt.adapters import html_cards

    url = "https://careers.example.com/"
    config = {
        "list_url": url,
        "render_list": True,
        "card": "article",
        "fields": {"role_title": "h3", "source_url": {"css": "a", "attr": "href"}},
    }
    monkeypatch.setattr(html_cards, "load_config", lambda *_: config)

    class Client:
        def rendered(self, page_url):
            assert page_url == url
            return url + "openings/", '<article><h3>Engineer</h3><a href="123">View</a></article>'

    adapter = html_cards.HtmlCardsAdapter()
    company = CompanyRef(name="Example", slug="example")
    jobs = asyncio.run(adapter.fetch_jobs(company, Client()))

    assert [job.source_url for job in jobs] == [url + "openings/123"]


def test_browser_next_pages_keep_older_listings_and_fetch_recent_details_first(monkeypatch):
    from datetime import datetime

    from jobhunt.adapters import generic_browser
    from jobhunt.crawl.polite import CachedResponse

    url = "https://careers.example.com/"
    config = {
        "list_url": url,
        "job_link_regex": r"/jobs/\d+$",
        "title_id_regex": r"\((\d+)\)$",
        "paging": {"next_click": ".next"},
        "list_summary": {
            "date_selector": ".posted",
            "location_selector": ".city",
            "detail_days": 7,
        },
    }
    monkeypatch.setattr(generic_browser, "load_config", lambda *_: config)
    monkeypatch.setattr(generic_browser, "utcnow", lambda: datetime(2026, 12, 2))
    calls = []

    async def click_through(_, client, board_url, paging, collect):
        for page in ([(1, "1 Dec 2026"), (2, "1 Nov 2026")], [(3, "2 Dec 2026")]):
            html = "".join(
                f'<h2><a href="/jobs/{jid}">Engineer ({jid})</a></h2>'
                f'<p><span class="posted">{posted}</span><span class="city">Mumbai</span></p>'
                for jid, posted in page
            )
            assert collect(board_url, html) == len(page)
        return 2, None

    monkeypatch.setattr(generic_browser.GenericBrowserAdapter, "_click_through", click_through)

    class Client:
        async def get_html(self, job_url, **_):
            calls.append(job_url)
            jid = job_url.rsplit("/", 1)[1]
            posting = {"@type": "JobPosting", "title": f"Engineer ({jid})"}
            html = f'<script type="application/ld+json">{json.dumps(posting)}</script>'
            return CachedResponse(job_url, 200, {}, html)

    adapter = generic_browser.GenericBrowserAdapter()
    company = CompanyRef(name="Example", slug="example")
    raws = asyncio.run(adapter.fetch_jobs(company, Client()))
    jobs = [adapter.normalize(raw, company) for raw in raws]

    assert calls == [url + "jobs/3", url + "jobs/1"]
    assert [job.job_id for job in jobs] == ["3", "1", "2"]
    assert raws[-1].listing_only
    assert jobs[-1].posted_date.isoformat() == "2026-11-01"
    assert jobs[-1].city == "Mumbai"
    assert not adapter.partial


def _url_paging(monkeypatch, pages: dict[int, list], next_selector: str | None):
    """generic_browser with ?page=N paging over rendered pages; a page's list of renders is
    served in order (an empty string = a render that came back before the list loaded)."""
    from jobhunt.adapters import generic_browser
    from jobhunt.crawl.polite import CachedResponse

    base = "https://careers.example.com/jobs/"
    paging = {"url": base + "?page={page}", "start": 2}
    if next_selector:
        paging["next_selector"] = next_selector
    config = {"list_url": base, "job_link_regex": r"/jobs/\d+$", "paging": paging}
    monkeypatch.setattr(generic_browser, "load_config", lambda *_: config)
    last = max(pages)

    def html(n: int) -> str:
        jobs = "".join(f'<a href="/jobs/{n * 10 + i}">job</a>' for i in range(2))
        more = f'<a class="next" href="?page={n + 1}">Next</a>' if n < last else ""
        return jobs + more

    queue = {n: list(renders) for n, renders in pages.items()}

    class Client:
        renders: list[int] = []

        def rendered(self, url):
            n = int(url.rsplit("=", 1)[1]) if "?page=" in url else 1
            self.renders.append(n)
            got = queue[n].pop(0) if queue.get(n) else ""
            return url, html(n) if got == "full" else got

        async def get_html(self, job_url, **_):
            posting = {"@type": "JobPosting", "title": "Engineer"}
            body = f'<script type="application/ld+json">{json.dumps(posting)}</script>'
            return CachedResponse(job_url, 200, {}, body)

    adapter = generic_browser.GenericBrowserAdapter()
    client = Client()
    raws = asyncio.run(adapter.fetch_jobs(CompanyRef(name="Example", slug="example"), client))
    return adapter, raws, client.renders


def test_browser_paging_retries_a_page_that_rendered_empty(monkeypatch):
    """Cognizant 2026-12-10: page 172 of 186 rendered empty once and paging ended there, so the
    jobs on the later pages were closed. One retry recovers the page."""
    pages = {1: ["full"], 2: ["", "full"], 3: ["full"]}
    adapter, raws, renders = _url_paging(monkeypatch, pages, next_selector=".next")
    assert renders == [1, 2, 2, 3]
    assert len(raws) == 6 and not adapter.partial


def test_browser_paging_empty_page_before_the_end_is_partial(monkeypatch):
    """Still empty after the retry while a Next link said more pages exist: the run is partial,
    so storage closes nothing (instead of closing every job after that page)."""
    pages = {1: ["full"], 2: ["", ""], 3: ["full"]}
    adapter, raws, _ = _url_paging(monkeypatch, pages, next_selector=".next")
    assert len(raws) == 2 and adapter.partial
    assert "pagination stopped: no new jobs on page 2" in adapter.last_note


def test_browser_paging_ends_where_the_next_link_disappears(monkeypatch):
    pages = {1: ["full"], 2: ["full"], 3: ["full"]}
    adapter, raws, renders = _url_paging(monkeypatch, pages, next_selector=".next")
    assert renders == [1, 2, 3]  # page 3 has no Next link: page 4 is never requested
    assert len(raws) == 6 and not adapter.partial


def test_location_variants():
    from jobhunt.adapters.base import parse_human_date, parse_location

    assert parse_location("India Remote").country == "India"
    assert parse_location("Bengaluru Hybrid").city == "Bengaluru"
    assert parse_location("Delhi&Mumbai").city == "Delhi"
    assert parse_location("Manesar").country == "India"
    assert parse_location("Pollachi").country == "India"
    assert parse_location("Gandhinagar").country == "India"
    assert parse_location("PAN India").country == "India"
    assert parse_location("Daman & Diu").city is None
    assert str(parse_human_date("18th Jun 2024")) == "2024-06-18"
