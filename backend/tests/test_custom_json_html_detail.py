"""custom_json `detail.css`: the job text is read from each job's HTML page (Hitachi Energy)."""

import asyncio
import json

import httpx
import pytest

from jobhunt.adapters import custom_json
from jobhunt.adapters.base import CompanyRef, RawJob
from jobhunt.crawl.polite import CachedResponse

CONFIG = {
    "request": {"url": "https://jobs.example/feed"},
    "items_path": "items",
    "fields": {
        "job_id": "url",
        "role_title": "title",
        "source_url": "url",
        "description_html": "_detail.description",
    },
    "job_id_regex": r"details/(\w+)",
    "detail": {"url": "{url}", "css": {"description": ".text"}},
}
PAGE = (
    '<div class="text"><p>First part.</p></div><nav>Menu</nav><div class="text">Second part.</div>'
)


class Client:
    def __init__(self, pages: dict):
        self.pages = pages  # job id -> (status, html), or an exception to raise
        self.opened: list[str] = []

    async def get(self, url, **_):
        items = [
            {"title": f"Job {j}", "url": f"https://jobs.example/details/{j}"} for j in self.pages
        ]
        return CachedResponse(url, 200, {}, json.dumps({"items": items}))

    async def get_html(self, url, **_):
        jid = url.removeprefix("https://jobs.example/details/")  # the address is used unquoted
        self.opened.append(jid)
        if isinstance(self.pages[jid], Exception):
            raise self.pages[jid]
        status, html = self.pages[jid]
        return CachedResponse(url, status, {}, html)


def run(monkeypatch, pages, known=()):
    monkeypatch.setattr(custom_json, "load_config", lambda *_: CONFIG)
    adapter, client = custom_json.CustomJsonAdapter(), Client(pages)
    ref = CompanyRef(name="Example", slug="example", known_ids=frozenset(known))
    raws = asyncio.run(adapter.fetch_jobs(ref, client))
    return adapter, client, raws, [adapter.normalize(r, ref) for r in raws]


def test_reads_every_match_and_skips_known_jobs(monkeypatch):
    _, client, raws, jobs = run(monkeypatch, {"A": (200, PAGE), "B": (200, PAGE)}, known=["B"])
    assert client.opened == ["A"]
    assert "First part." in jobs[0].description_text and "Second part." in jobs[0].description_text
    assert "Menu" not in jobs[0].description_text
    assert [r.listing_only for r in raws] == [False, True]


def test_page_without_the_text_or_gone_keeps_the_job(monkeypatch):
    pages = {"A": (200, "<p>x</p>"), "B": (404, ""), "C": httpx.ConnectError("x"), "D": (200, PAGE)}
    adapter, client, _, jobs = run(monkeypatch, pages)
    assert client.opened == ["A", "B", "C", "D"]
    assert [bool(j.description_text) for j in jobs] == [False, False, False, True]
    assert adapter.last_note == "4 items; 2 detail requests failed"


@pytest.mark.parametrize("status", [429, 503])
def test_stops_opening_pages_when_the_site_says_slow_down(monkeypatch, status):
    pages = {"A": (200, PAGE), "B": (status, ""), "C": (200, PAGE), "D": (200, PAGE)}
    adapter, client, _, jobs = run(monkeypatch, pages, known=["D"])
    assert client.opened == ["A", "B"]
    assert len(jobs) == 4 and jobs[0].description_text
    assert adapter.last_note == "4 items; 2 detail requests failed"


def test_drop_fields_also_removes_them_from_the_detail(monkeypatch):
    """A field dropped from the per-job answer must not reach the raw record either."""
    config = {
        "request": {"url": "https://jobs.example/feed"},
        "items_path": "items",
        "fields": {"job_id": "id", "description_html": "_detail.text"},
        "detail": {"url": "https://jobs.example/api/{id}"},
        "drop_fields": ["_detail.recruiter"],
    }
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)

    class ApiClient:
        async def get(self, url, **_):
            data = {"items": [{"id": "7"}]}
            if url.endswith("/api/7"):
                data = {"text": "Sell bikes", "recruiter": {"name": "A Person"}}
            return CachedResponse(url, 200, {}, json.dumps(data))

    adapter = custom_json.CustomJsonAdapter()
    ref = CompanyRef(name="Example", slug="example")
    raws = asyncio.run(adapter.fetch_jobs(ref, ApiClient()))
    assert raws[0].listing == {"id": "7", "_detail": {"text": "Sell bikes"}}
    assert adapter.normalize(raws[0], ref).description_text == "Sell bikes"


def test_description_ends_with_the_recruiters_note(monkeypatch):
    """Decathlon: the note and name are kept for candidates; jobs without them get no empty label."""
    config = {
        "fields": {
            "description_html": [
                "text",
                "<p>{note.text}</p>",
                "<p>Recruiter: {note.author.name}</p>",
            ]
        }
    }
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)
    ref = CompanyRef(name="Example", slug="example")

    def text(item):
        raw = RawJob(source_id="1", source_url=None, listing=item)
        return custom_json.CustomJsonAdapter().normalize(raw, ref).description_text

    note = {"text": "Skills < attitude", "author": {"name": "A Person"}}
    assert text({"text": "<p>Sell bikes</p>", "note": note}).split("\n\n") == [
        "Sell bikes", "Skills < attitude", "Recruiter: A Person"
    ]  # fmt: skip
    assert text({"text": "<p>Sell bikes</p>", "note": {"text": "Hi", "author": None}}).endswith(
        "Hi"
    )
    assert text({"text": "<p>Sell bikes</p>", "note": None}) == "Sell bikes"


def test_a_list_in_a_description_becomes_bullets(monkeypatch):
    """Fynd sends requirements as lists; an empty one leaves no heading behind."""
    parts = ["<p>{goal}</p>", "<h3>Must have</h3>{must}", "<h3>Nice to have</h3>{nice}"]
    monkeypatch.setattr(
        custom_json, "load_config", lambda *_: {"fields": {"description_html": parts}}
    )
    item = {"goal": "Grow", "must": ["2+ years", "R&D <lab>"], "nice": []}
    job = custom_json.CustomJsonAdapter().normalize(
        RawJob(source_id="1", source_url=None, listing=item),
        CompanyRef(name="Example", slug="example"),
    )
    assert job.description_html == (
        "<p>Grow</p>\n<h3>Must have</h3><ul><li>2+ years</li><li>R&amp;D &lt;lab&gt;</li></ul>"
    )


def test_newest_jobs_are_opened_first(monkeypatch):
    dates = {"A": "2026-12-01", "B": "2026-12-20", "C": None, "D": "2026-12-10"}

    class Dated(Client):
        async def get(self, url, **_):
            items = [{"title": j, "url": f"https://jobs.example/details/{j}", "posted": d}
                     for j, d in dates.items()]  # fmt: skip
            return CachedResponse(url, 200, {}, json.dumps({"items": items}))

    config = {**CONFIG, "fields": {**CONFIG["fields"], "posted_date": "posted"}}
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)
    client = Dated({"A": (429, ""), "B": (200, PAGE), "C": (200, PAGE), "D": (200, PAGE)})
    adapter = custom_json.CustomJsonAdapter()
    raws = asyncio.run(adapter.fetch_jobs(CompanyRef(name="Example", slug="example"), client))
    assert client.opened == ["B", "D", "A"]  # stopped at A, before the undated one
    assert [r.source_id for r in raws] == ["A", "B", "C", "D"]
    assert "2 detail requests failed" in adapter.last_note
