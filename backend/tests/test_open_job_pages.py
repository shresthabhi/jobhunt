"""A click on a card leaves the list, and going back lands on page 1 (ManpowerGroup)."""

import asyncio

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright
from selectolax.lexbor import LexborHTMLParser

from jobhunt.adapters.generic_browser import GenericBrowserAdapter

URL = "https://jobs.example/jobs"
SPEC = {
    "card": ".card",
    "id": ".code",
    "page_id": ".head .code",
    "text": [".text", ".skill"],
    "values": {"posted": ".posted"},
    "page_links": ".pager a",
}
# 4 pages of 2 jobs; like the real pager, only pages near the current one and the last are shown
PAGE = """<main></main><script>
const main = document.querySelector('main');
let current = 1;
function list(n) {
  current = n;
  const jobs = [2 * n - 1, 2 * n].map(i =>
    `<div class="card" onclick="job(${i})"><b class="code"> JOB/${i} </b></div>`);
  const shown = [n - 1, n, n + 1, 4].filter((p, i, all) => p > 0 && p < 5 && all.indexOf(p) === i);
  const cards = main.querySelector('.cards')?.innerHTML ?? jobs.join('');
  main.innerHTML = '<div class="cards">' + cards + '</div><div class="pager">' + shown.map(p =>
    `<a class="${p === n ? 'on' : ''}" onclick="list(${p})"> ${p} </a>`).join('') + '</div>';
  setTimeout(() => {  // the new cards load after the pager has moved on
    const box = main.querySelector('.cards');
    if (box && current === n) box.innerHTML = jobs.join('');
  }, 60);
}
function job(i) {
  history.pushState(0, '', '/job/' + (100 + i));
  main.innerHTML = '';
  setTimeout(() => main.innerHTML = `<div class="head"><i class="code">JOB/${i}</i>
    <i class="posted">Posted: ${i}-Dec-2026</i></div>
    <div class="text">Text ${i}</div><span class="skill">A</span><span class="skill">B</span>`, 30);
}
addEventListener('popstate', () => list(1));
list(3);
</script>"""


def read(skip, html=PAGE, spec=SPEC):
    waits = []

    async def wait(url):
        waits.append(url)

    async def run():
        async with async_playwright() as p:
            try:
                browser = await p.chromium.launch()
            except PlaywrightError:
                pytest.skip("Chromium is not installed")
            page = await browser.new_page()
            await page.route("**/*", lambda r: r.fulfill(body=html, content_type="text/html"))
            await page.goto(URL)
            await GenericBrowserAdapter._open_job_pages(page, spec, ".pager .on", wait, skip)
            result = await page.content()
            await browser.close()
            return LexborHTMLParser(result)

    return asyncio.run(run()), waits


def test_each_card_gets_its_own_page_and_the_list_returns_to_where_it_was():
    tree, waits = read(lambda code: False)
    first, opened = (c.attributes for c in tree.css(".card"))
    assert tree.css_first(".pager .on").text(strip=True) == "3" and len(waits) == 2
    assert first["data-panel-html"].startswith("<div>Text 5</div>")
    assert opened["data-panel-url"] == "https://jobs.example/job/106"
    assert opened["data-panel-posted"] == "Posted: 6-Dec-2026"
    assert opened["data-panel-html"] == "<div>Text 6</div>\n<div>A</div>\n<div>B</div>"


def test_a_job_whose_text_is_stored_is_not_opened():
    tree, waits = read(lambda code: code == "JOB/5")
    assert len(waits) == 1
    assert ["data-panel-url" in c.attributes for c in tree.css(".card")] == [False, True]


def test_job_number_in_the_link_and_back_stays_on_the_page():
    """TCS: the card's link holds the number, the page shows it without the letter, and some
    pages have an empty text."""
    html = (
        PAGE.replace("popstate', () => list(1)", "popstate', () => list(3)")
        .replace(
            '<div class="card" onclick="job(${i})">',
            '<div class="card" data-n="/jobs/${i}J" onclick="job(${i})">',
        )
        .replace("Text ${i}", "")
    )
    spec = {k: v for k, v in SPEC.items() if k != "page_links"} | {
        "id": {"attr": "data-n", "regex": r"/jobs/(\w+)"},
        "page_id_regex": r"\d+",
    }
    tree, _ = read(lambda code: code == "5J", html, spec)
    known, opened = (c.attributes for c in tree.css(".card"))
    assert "data-panel-url" not in known
    assert opened["data-panel-url"] == "https://jobs.example/job/106"
    assert opened["data-panel-html"] == "<div></div>\n<div>A</div>\n<div>B</div>"
