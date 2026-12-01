"""SmartRecruiters via its public careers pages.

api.smartrecruiters.com/robots.txt disallows all crawlers except LinkedInBot, so the API is not
used. careers.smartrecruiters.com/{id} server-renders links to (a subset of) jobs; each job page
carries schema.org JobPosting microdata. Jobs behind "show more" (API-only) are NOT reachable;
fetch_jobs reports advertised vs reachable counts via `self.last_note`.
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
from jobhunt.adapters.schema_org import job_posting, posting_location
from jobhunt.crawl.polite import PoliteClient


class SmartRecruitersAdapter:
    name = "smartrecruiters"
    partial = True  # jobs behind "show more" are API-only (robots-disallowed): never a full list

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "SmartRecruiters" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        token = company.board_token
        url = f"https://careers.smartrecruiters.com/{token}"
        r = await client.get_html(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        links = list(
            dict.fromkeys(
                re.findall(
                    rf"https://jobs\.smartrecruiters\.com/{re.escape(token)}/\d+[^\"'\s<]*", r.text
                )
            )
        )
        tree = HTMLParser(r.text)
        advertised = 0
        for el in tree.css(".js-more-text, .opening-jobs-count, h3"):
            m = re.fullmatch(r"\s*(\d+)\s+jobs?\s*", el.text() or "")
            if m:
                advertised += int(m[1])
        self.last_note = f"{len(links)} job links reachable without the API" + (
            f" of {advertised} advertised" if advertised else ""
        )
        out = []
        for link in links:
            page = await client.get_html(link, detail=True)
            if page.status_code != 200:
                continue
            post = job_posting(page.text) or {}
            jid = re.search(r"/(\d+)", link.split(token, 1)[1])
            out.append(
                RawJob(
                    source_id=jid[1] if jid else None,
                    source_url=link,
                    listing=post,
                    page_html=page.text,
                )
            )
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        parts = [p.get(k) for k in ("description", "responsibilities", "qualifications")]
        html = "\n".join(x for x in parts if x) or None
        loc = parse_location(posting_location(p))
        return Job(
            job_id=raw.source_id or raw.source_url,
            company_name=company.name,
            role_title=clean(p.get("title")),
            posted_date=parse_date(p.get("datePosted")),
            posted_date_raw=p.get("datePosted"),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(p.get("employmentType")),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="SmartRecruiters",
            source_url=raw.source_url,
        )
