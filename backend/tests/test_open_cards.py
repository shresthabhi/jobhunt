"""Lists whose text and link only show after clicking a card (Moglix), read in a real browser."""

import asyncio

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from jobhunt.adapters import html_cards
from jobhunt.adapters.base import CompanyRef, RawJob
from jobhunt.adapters.generic_browser import GenericBrowserAdapter

URL = "https://jobs.example/list"
SPEC = {"card": ".card", "panel": ".panel", "text": ".panel > .text"}
PAGE = """
<div class="card" onclick="show(1)"><p>Engineer</p><i>25-12-2026</i></div>
<div class="card" onclick="show(2)"><p>Analyst</p><i>02-06-2026</i></div>
<script>
  function show(n) {
    const p = document.createElement('div');
    p.className = 'panel';
    p.innerHTML = '<b>Apply</b><div class="text"><p>Text "' + n + '"</p></div>';
    document.body.append(p);
    history.pushState(0, '', '?job=' + n);
  }
  addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    document.querySelector('.panel').remove();
    history.pushState(0, '', location.pathname);
  });
</script>"""
CONFIG = {
    "card": ".card",
    "list_url": URL,
    "fields": {
        "job_id": {"attr": "data-panel-url", "regex": r"job=(\d+)"},
        "source_url": {"attr": "data-panel-url"},
        "description_html": {"attr": "data-panel-html"},
        "role_title": "p",
        "posted_date": "i",
    },
    "date_formats": {"posted_date": "dmy"},
}


async def _open() -> str:
    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch()
        except PlaywrightError:
            pytest.skip("Chromium is not installed")
        page = await browser.new_page()
        await page.route("**/*", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
        await page.goto(URL)
        await GenericBrowserAdapter._open_cards(page, SPEC)
        assert page.url == URL and await page.locator(".panel").count() == 0
        html = await page.content()
        await browser.close()
        return html


def test_each_card_gets_its_own_panel_text_and_link(monkeypatch):
    monkeypatch.setattr(html_cards, "load_config", lambda *_: CONFIG)
    rows = [
        {k: html_cards._pick(card, spec, URL) for k, spec in CONFIG["fields"].items()}
        for card in html_cards.HTMLParser(asyncio.run(_open())).css(".card")
    ]
    ref = CompanyRef(name="Example", slug="example")
    jobs = [
        html_cards.HtmlCardsAdapter().normalize(
            RawJob(source_id=r["job_id"], source_url=r["source_url"], listing=r), ref
        )
        for r in rows
    ]
    assert [(j.job_id, j.role_title, j.description_text) for j in jobs] == [
        ("1", "Engineer", 'Text "1"'),
        ("2", "Analyst", 'Text "2"'),
    ]
    assert [j.source_url for j in jobs] == [f"{URL}?job=1", f"{URL}?job=2"]
    assert [str(j.posted_date) for j in jobs] == ["2026-12-25", "2026-06-02"]
