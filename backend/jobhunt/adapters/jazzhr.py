"""JazzHR career sites ({sub}.applytojob.com/apply): server-rendered list + job pages.

Job pages always have a header (title, Location, Type, Department) and #job-description; some
companies also emit JobPosting JSON-LD (posted date, valid-through), others don't, in which
case those dates stay null. JazzHR's "Experience" attribute is a level ("Entry Level"), not
years, so it isn't stored as experience.
"""

from __future__ import annotations

import re

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    normalize_employment_type,
    parse_date,
    parse_location,
)  # fmt: skip
from jobhunt.adapters.schema_org import job_posting
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient

_CODE = re.compile(r"/apply/([A-Za-z0-9]{6,})/")


def _attr(tree: HTMLParser, title: str) -> str | None:
    n = tree.css_first(f'.job-attributes-container [title="{title}"]')
    return clean(n.text(strip=True)) if n else None


class JazzHRAdapter:
    name = "jazzhr"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "JazzHR" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        base = f"https://{company.board_token}.applytojob.com"
        r = await client.get_html(f"{base}/apply")
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {base}/apply")
        tree = HTMLParser(r.text)
        items: dict[str, dict] = {}
        for li in tree.css(".list-group-item"):
            a = li.css_first(".list-group-item-heading a")
            href = a.attributes.get("href") if a else None
            m = _CODE.search(href or "")
            if not m or m[1] in items:
                continue
            items[m[1]] = {"code": m[1], "url": href if href.startswith("http") else base + href,
                           "title": a.text(strip=True)}  # fmt: skip
        if not items and "jobs-list" not in r.text and "list-group" not in r.text:
            raise AdapterError(f"no job list found on {base}/apply (page layout changed?)")
        out = []
        for i, it in enumerate(items.values(), 1):
            progress.stage(f"fetching job pages {i}/{len(items)}")
            d = await client.get_html(it["url"])
            detail = None
            if d.status_code == 200:
                t = HTMLParser(d.text)
                desc = t.css_first("#job-description")
                h = t.css_first(".job-header h2") or t.css_first(".job-header h1")
                detail = {
                    "title": h.text(strip=True) if h else None,
                    "location": _attr(t, "Location"),
                    "type": _attr(t, "Type"),
                    "department": _attr(t, "Department"),
                    "description_html": desc.html if desc else None,
                    "ld": job_posting(d.text) or {},
                }
            out.append(RawJob(source_id=it["code"], source_url=it["url"], listing=it,
                              detail=detail))  # fmt: skip
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        it, d = raw.listing, raw.detail or {}
        ld = d.get("ld") or {}
        loc = parse_location(d.get("location"))
        html = d.get("description_html")
        etype = ld.get("employmentType") if isinstance(ld.get("employmentType"), str) else None
        return Job(
            job_id=it["code"],
            company_name=company.name,
            role_title=clean(d.get("title")) or clean(it.get("title")),
            department=d.get("department"),
            posted_date=parse_date(ld.get("datePosted")),
            posted_date_raw=clean(ld.get("datePosted")),
            closing_date=parse_date(ld.get("validThrough")),
            closing_date_raw=clean(ld.get("validThrough")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(d.get("type") or etype),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="JazzHR",
            source_url=raw.source_url,
        )
