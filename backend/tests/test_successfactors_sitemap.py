"""SuccessFactors sitemap mode: job URLs whose ISO-3 slug code names another country are skipped
before fetching (the country filter otherwise costs one request per foreign job page)."""

import asyncio

from jobhunt.adapters import successfactors as sf
from jobhunt.adapters.base import CompanyRef
from jobhunt.crawl.polite import CachedResponse

ORIGIN = "https://careers.example.com"
JOBS = {
    f"{ORIGIN}/job/Pune-Developer-L3-IND-411001/101/": "India",
    f"{ORIGIN}/job/Austin-Developer-USA-78701/102/": "USA",
    f"{ORIGIN}/job/Gurugram-Senior-Analyst-LUX/103/": "India page, LUX code",
    f"{ORIGIN}/job/Some-Role-Without-Code/104/": "no code",
}
SITEMAP = "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in JOBS) + "</urlset>"


class FakeClient:
    def __init__(self):
        self.requested: list[str] = []

    async def get_html(self, url, **kw):
        self.requested.append(url)
        text = SITEMAP if url.endswith("sitemap.xml") else "<html></html>"
        return CachedResponse(url=url, status_code=200, headers={}, text=text)


def test_slug_country():
    assert sf._slug_country(f"{ORIGIN}/job/Pune-Developer-L3-IND-411001/101/") == "India"
    assert sf._slug_country(f"{ORIGIN}/job/Cebu-Developer-PHL-6000/1/") == "Philippines"
    assert sf._slug_country(f"{ORIGIN}/job/Some-Role-Without-Code/104/") is None
    assert sf._slug_country(None) is None


def test_sitemap_skips_foreign_url_codes(monkeypatch):
    monkeypatch.setattr(sf, "load_user_config", lambda: {"scrape": {"countries": ["India"]}})
    monkeypatch.setattr(sf, "parse_list_page", lambda text, origin: ([], None))
    monkeypatch.setattr(sf, "parse_job_page", lambda text: {"md": {"title": "x"}, "props": {},
                                                           "labels": {}, "description_html": None})  # fmt: skip
    monkeypatch.setattr(sf.SuccessFactorsAdapter, "_country", lambda self, raw: None)
    client = FakeClient()
    ref = CompanyRef(name="Example", slug="example", platform="SAP SuccessFactors",
                     careers_url=f"{ORIGIN}/")  # fmt: skip
    adapter = sf.SuccessFactorsAdapter()
    raws = asyncio.run(adapter.fetch_jobs(ref, client))
    fetched = {r.source_url for r in raws}
    assert f"{ORIGIN}/job/Austin-Developer-USA-78701/102/" not in client.requested
    assert f"{ORIGIN}/job/Gurugram-Senior-Analyst-LUX/103/" not in client.requested  # known cost
    assert fetched == {f"{ORIGIN}/job/Pune-Developer-L3-IND-411001/101/",
                       f"{ORIGIN}/job/Some-Role-Without-Code/104/"}  # fmt: skip
    assert "2 skipped by the country code in the job URL" in adapter.last_note
