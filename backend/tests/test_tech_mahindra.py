"""Tech Mahindra: job pages open only through the list's form, one visit at a time."""

import asyncio
from datetime import date

import pytest

from jobhunt.adapters import tech_mahindra as tm
from jobhunt.adapters.base import CompanyRef
from jobhunt.adapters.registry import adapter_for
from jobhunt.crawl.polite import CachedResponse

IT, BPS = tm.LISTS
JOBS = {"1": "Python Lead", "2": "Tester", "3": "SAP Lead"}
PAGES = [["1", "2"], ["3"]]


def list_page(number: int) -> str:
    cards = "".join(
        f"""<div class="title2"><input type="hidden" name="c{c}" id="x_HdnJobCode" value="{c}">
        <span>IT </span><div style="margin: 5px; font-size: 13px;"> {JOBS[c]} </div>
        <p><b>Skill Set </b>: Python <br><b>Experience</b> : 5 - 15 Years <br>
        <b>Location</b> : PUNE </p><input type="submit" name="open{c}" value="Apply/Shortlist"></div>"""
        for c in PAGES[number]
    )
    pager = "".join(
        f'<a id="rptPager_{i}" class="page_{"disabled" if i == number else "enabled"}" '
        f"href=\"javascript:__doPostBack('p{i}','')\">{i}</a>"
        for i in range(len(PAGES))
    )
    return (
        f'<form><input type="hidden" name="__EVENTTARGET" value="">'
        f'<input type="hidden" name="__VIEWSTATE" value="s{number}">'
        f'<select name="country"><option value="0">All</option></select>'
        f'<table id="a_DataListRecommended"><tr><td>{cards}</td></tr></table>{pager}</form>'
    )


def job_page(title: str) -> str:
    return f"""<span id="a_lblDesignationName">{title}</span><div id="a_JDSetion">
    <h3>Job Description</h3><ul class="skillset">
    <li><b>Skill Set :</b><span> Python,GCP </span></li>
    <li><b>Total Experience :</b><span> 5.00 to 15.00 Years </span></li>
    <li><b>Job Post Date : </b><span> 12/08/2026 </span></li>
    <li><b>Job Expiry Date : </b><span> 31/12/2026 </span></li>
    <li><b>Location : </b><span> PUNE [India] </span></li>
    <li><b>Job Reference No : </b><span> 77 </span></li></ul>
    <div><h3>Job Summary</h3><p>Build {title} things</p></div>
    <div><h3>Recommend to Friend</h3>Please enter your Name</div></div>"""


class Site:
    """Remembers the job whose button was pressed, like the real site."""

    def __init__(self, answers=None):
        self.chosen, self.opened, self.answers = None, [], answers or {}

    async def get_html(self, url, **kw):
        return await self.request("GET", url, **kw)

    async def request(self, method, url, *, form=None, use_cache=True, store=True, **_):
        assert not use_cache and not store  # every job has the same address
        status, text = 200, ""
        if url == tm.JOB_PAGE:
            self.opened.append(self.chosen)
            status, text = self.answers.get(self.chosen, (200, job_page(JOBS[self.chosen])))
        elif url == IT and method == "GET":
            text = list_page(0)
        elif url == IT and form["__EVENTTARGET"]:
            text = list_page(int(form["__EVENTTARGET"][1:]))
        elif url == IT:
            assert form["country"] == "0" and form["__VIEWSTATE"].startswith("s")
            self.chosen = next(k[4:] for k in form if k.startswith("open"))
        return CachedResponse(url, status, {}, text)


def fetch(site, known=()):
    ref = CompanyRef(
        name="Tech Mahindra",
        slug="tech-mahindra",
        careers_url="https://careers.techmahindra.com/",
        known_ids=frozenset(known),
    )
    adapter = adapter_for(ref)
    assert adapter.name == "tech_mahindra"
    adapter = type(adapter)()
    raws = asyncio.run(adapter.fetch_jobs(ref, site))
    return adapter, raws, {r.source_id: adapter.normalize(r, ref) for r in raws}


def test_every_job_gets_its_own_text_and_facts():
    adapter, _, jobs = fetch(Site())
    assert not adapter.partial and list(jobs) == ["1", "2", "3"]
    job = jobs["1"]
    assert job.description_text.startswith("Build Python Lead things")
    assert "Skill set: Python,GCP" in job.description_text
    assert "Job reference: 77" in job.description_text and "Friend" not in job.description_text
    assert (job.city, job.country) == ("Pune", "India")
    assert (job.experience_min_years, job.experience_max_years) == (5, 15)
    assert (job.posted_date, job.closing_date) == (date(2026, 8, 12), date(2026, 12, 31))
    assert "SAP Lead" in jobs["3"].description_text


def test_a_known_job_is_kept_without_opening_its_page():
    site = Site()
    _, raws, _ = fetch(site, known={"1", "3"})
    assert site.opened == ["2"]
    assert [r.listing_only for r in raws] == [True, False, True]


@pytest.mark.parametrize(
    "page",
    [job_page("Another job"), '<div id="a_jpnJob">This job does not belong to your country</div>'],
)
def test_a_page_that_is_not_this_job_leaves_it_without_text(page):
    adapter, _, jobs = fetch(Site({"2": (200, page)}))
    assert jobs["2"].description_text is None and jobs["2"].experience_min_years == 5
    assert jobs["3"].description_text and "1 without text" in adapter.last_note


def test_asked_to_slow_down_keeps_the_whole_list():
    site = Site({"1": (429, "")})
    adapter, _, jobs = fetch(site)
    assert site.opened == ["1"] and len(jobs) == 3 and not adapter.partial
