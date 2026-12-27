"""Job pages behind links that change on every load (ICICI Prudential Life), data carried as JSON
in the job page (Zee) and experience given in months (Can Fin Homes)."""

import asyncio
import json
from itertools import count
from types import SimpleNamespace

import pytest

from jobhunt.adapters import custom_json, html_cards
from jobhunt.adapters.base import CompanyRef, RawJob


class ChangingLinks:
    def __init__(self):
        self.load, self.opened = count(), []

    async def get_html(self, url, **_):
        if "/job/" in url:
            self.opened.append(url)
            return SimpleNamespace(status_code=200, text=f"<p class='jd'>Text {url[-1]}</p>")
        n = next(self.load)
        cards = "".join(
            f'<div class="job"><a href="/job/{n}-{i}">Clerk</a><i>Pune</i><b>{years}</b></div>'
            for i, years in enumerate(("1-2 Years", "3-5 Years"))
        )
        return SimpleNamespace(status_code=200, text=cards)


def test_a_changing_link_opens_the_page_but_is_not_the_jobs_identity(monkeypatch):
    config = {
        "list_url": "https://x.com/jobs",
        "card": ".job",
        "fields": {"role_title": "a", "location": "i", "experience": "b"},
        "id_fields": ["role_title", "location", "experience"],
        "detail": {"link": {"css": "a", "attr": "href"}, "description": ".jd"},
    }
    monkeypatch.setattr(html_cards, "load_config", lambda *_: config)
    client = ChangingLinks()

    def fetch(known=()):
        ref = CompanyRef(name="Example", slug="example", known_ids=frozenset(known))
        adapter = html_cards.HtmlCardsAdapter()
        raws = asyncio.run(adapter.fetch_jobs(ref, client))
        return raws, [adapter.normalize(r, ref) for r in raws]

    _, first = fetch()
    assert [j.description_text for j in first] == ["Text 0", "Text 1"]
    assert len({j.job_id for j in first}) == 2
    assert {j.source_url for j in first} == {"https://x.com/jobs"}
    raws, second = fetch(known={first[0].job_id})  # new links, same jobs
    assert [j.job_id for j in second] == [j.job_id for j in first]
    assert [r.listing_only for r in raws] == [True, False]
    assert client.opened[2:] == ["https://x.com/job/1-1"]


def test_detail_from_json_in_the_job_page():
    data = json.dumps({"props": {"job": {"skills": "SQL"}}})
    pages = {"1": f'<script id="D" type="application/json">{data}</script>', "2": "<p>Gone</p>"}

    class Client:
        async def get_html(self, url, **_):
            return SimpleNamespace(status_code=200, text=pages[url[-1]], challenged=False)

    adapter, items = custom_json.CustomJsonAdapter(), [{"id": "1"}, {"id": "2"}]
    det = {"url": "https://x.com/{id}", "json_css": "script#D", "item_path": "props.job"}
    asyncio.run(adapter._details(Client(), det, items))
    assert items[0]["_detail"] == {"skills": "SQL"} and items[1]["_detail"] is None
    assert adapter.detail_failed == 1


@pytest.mark.parametrize(
    ("extra", "low", "high", "expected"),
    [
        ({"experience_unit": "months"}, "48", "240", (4, 20)),
        ({"experience_zero_is_blank": True}, 0, 0, (None, None)),
        ({"experience_zero_is_blank": True}, 0, 5, (0, 5)),
        ({}, 0, 0, (0, 0)),
    ],
)
def test_experience_as_the_site_means_it(monkeypatch, extra, low, high, expected):
    config = {"fields": {"experience_min": "lo", "experience_max": "hi"}, **extra}
    monkeypatch.setattr(custom_json, "load_config", lambda *_: config)
    raw = RawJob(source_id="1", source_url=None, listing={"lo": low, "hi": high})
    job = custom_json.CustomJsonAdapter().normalize(raw, CompanyRef(name="E", slug="e"))
    assert (job.experience_min_years, job.experience_max_years) == expected
