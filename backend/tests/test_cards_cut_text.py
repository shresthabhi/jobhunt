"""A list that shows the start of the text, and none for most jobs (Canara HSBC Life)."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest

from jobhunt.adapters import html_cards
from jobhunt.adapters.base import CompanyRef
from jobhunt.util import utcnow

CONFIG = {
    "list_url": "https://x.com/jobs",
    "card": ".job",
    "fields": {
        "job_id": "i",
        "role_title": "a",
        "source_url": {"css": "a", "attr": "href"},
        "description_html": {"css": "p", "html": True},
    },
    "detail": {
        "when": {"field": "description_html", "regex": r"\.\.\.\s*$"},
        "description": ".jd",
        "remove": ".jd h3",
        "remove_repeats": ".jd .duties",
    },
}


class Client:
    def __init__(self, duties):
        self.opened, self.duties = [], duties

    async def get_html(self, url, **_):
        if url != CONFIG["list_url"]:
            self.opened.append(url)
            duties = f"<div class='duties'><h3>Duties</h3>{self.duties}</div>"
            text = f"<div class='jd'><h3>Job</h3>Sell all day {duties}</div>"
            return SimpleNamespace(status_code=200, text=text)
        texts = {"1": "Sell al...", "2": "Manage", "3": ""}
        cards = (
            f"<div class='job'><i>{n}</i><a href='/job/{n}'>Associate</a><p>{t}</p></div>"
            for n, t in texts.items()
        )
        return SimpleNamespace(status_code=200, text="".join(cards))


@pytest.mark.parametrize(
    ("duties", "text"),
    [("Sell all day", "Sell all day"), ("Meet targets", "Sell all day Meet targets")],
)
def test_only_cut_off_texts_open_the_job_page(monkeypatch, duties, text):
    monkeypatch.setattr(html_cards, "load_config", lambda *_: CONFIG)
    client, adapter = Client(duties), html_cards.HtmlCardsAdapter()
    ref = CompanyRef(name="Example", slug="example")
    jobs = [adapter.normalize(r, ref) for r in asyncio.run(adapter.fetch_jobs(ref, client))]
    assert client.opened == ["https://x.com/job/1"]
    assert [" ".join((j.description_text or "").split()) for j in jobs] == [text, "Manage", ""]


@pytest.mark.parametrize(
    ("text", "days"),
    [("54 minutes ago", 0), ("3 days ago", 3), ("2 weeks ago", None), ("2026 years ago", None)],
)
def test_only_days_and_hours_ago_are_a_date(text, days):
    expected = None if days is None else (utcnow() - timedelta(days=days)).date()
    if days == 0:
        expected = (utcnow() - timedelta(minutes=54)).date()
    assert html_cards._days_ago(text) == expected
