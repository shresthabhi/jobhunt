"""A cards config can read a value from the job page's <head> (Barclays keeps its date there)."""

import asyncio
from types import SimpleNamespace

from jobhunt.adapters import html_cards
from jobhunt.adapters.base import CompanyRef

LIST = '<div class="job"><a href="/job/1">Analyst</a></div><div class="job"><a href="/job/2">Lead</a></div>'
LD = '<script type="application/ld+json">{"datePosted":"2026-12-25"}</script>'
PAGES = {
    "https://x.com/jobs": LIST,
    "https://x.com/job/1": f"<html><head>{LD}</head><body><p class='jd'>Sell</p></body></html>",
    "https://x.com/job/2": f"<html><head>{LD}</head><body><p class='jd'>Run</p>"
    + LD.replace("25", "20")
    + "</body></html>",
}


class Client:
    async def get_html(self, url, **_):
        return SimpleNamespace(status_code=200, text=PAGES[url])


def test_posting_date_from_the_page_head_when_the_body_has_none(monkeypatch):
    config = {
        "list_url": "https://x.com/jobs",
        "card": ".job",
        "fields": {"role_title": "a", "source_url": {"css": "a", "attr": "href"}},
        "detail": {
            "description": ".jd",
            "fields": {
                "posted_date": {
                    "css": 'script[type="application/ld+json"]',
                    "regex": r'"datePosted":\s*"(\d{4}-\d\d-\d\d)',
                }
            },
        },
        "date_formats": {"posted_date": "iso"},
    }
    monkeypatch.setattr(html_cards, "load_config", lambda *_: config)
    adapter, ref = html_cards.HtmlCardsAdapter(), CompanyRef(name="Example", slug="example")
    jobs = [adapter.normalize(r, ref) for r in asyncio.run(adapter.fetch_jobs(ref, Client()))]
    assert [j.description_text for j in jobs] == ["Sell", "Run"]
    assert [str(j.posted_date) for j in jobs] == ["2026-12-25", "2026-12-20"]  # body wins
