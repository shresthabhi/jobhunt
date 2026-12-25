"""A browser config whose list_url is the employer's XML sitemap (MSCI)."""

import asyncio
import json

from jobhunt.adapters import generic_browser
from jobhunt.adapters.base import CompanyRef
from jobhunt.crawl.polite import CachedResponse

SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://careers.example.com/about</loc></url>
<url><loc>
  https://careers.example.com/job/analyst/2026-1
</loc></url>
<url><loc>https://careers.example.com/job/analyst/2026-1</loc></url>
<url><loc>https://www.linkedin.com/job/analyst/2026-2</loc></url>
</urlset>"""


def test_sitemap_addresses_are_read_as_job_links(monkeypatch):
    config = {
        "list_url": "https://careers.example.com/sitemap.xml",
        "job_link_regex": r"/job/[^/]+/\d{4}-\d+$",
        "render_list": False,
        "render_detail": False,
    }
    monkeypatch.setattr(generic_browser, "load_config", lambda *_: config)
    posting = json.dumps({"@type": "JobPosting", "title": "Analyst"})

    class Client:
        async def get_html(self, url, **_):
            page = f'<script type="application/ld+json">{posting}</script>'
            return CachedResponse(url, 200, {}, SITEMAP if url.endswith(".xml") else page)

    company = CompanyRef(name="Example", slug="example")
    jobs = asyncio.run(generic_browser.GenericBrowserAdapter().fetch_jobs(company, Client()))
    assert [job.source_url for job in jobs] == ["https://careers.example.com/job/analyst/2026-1"]
