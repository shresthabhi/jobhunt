"""Freshteam career sites ({sub}.freshteam.com/jobs): server-rendered list + JobPosting JSON-LD
on each job page.

Location comes from the list card (the JSON-LD address has region/locality swapped); posted
date, employment type and description come from the job page's JSON-LD.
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
    unescape_html,
)  # fmt: skip
from jobhunt.adapters.schema_org import job_posting, posting_location
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient

_ID = re.compile(r"^/jobs/([A-Za-z0-9_-]+)(?:/|$)")


class FreshteamAdapter:
    name = "freshteam"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Freshteam" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        base = f"https://{company.board_token}.freshteam.com"
        r = await client.get_html(f"{base}/jobs")
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {base}/jobs")
        tree = HTMLParser(r.text)
        cards: dict[str, dict] = {}
        for a in tree.css("a.heading[href^='/jobs/']"):
            href = a.attributes.get("href") or ""
            m = _ID.match(href)
            if not m or m[1] in cards:
                continue
            title = a.css_first(".job-title")
            info = a.css_first(".location-info")
            lines = [x.strip() for x in (info.text(separator="\n") if info else "").split("\n")]
            lines = [x for x in lines if x]
            cards[m[1]] = {
                "id": m[1],
                "url": base + href,
                "title": title.text(strip=True) if title else None,
                "location": lines[0] if lines else None,
                "job_type_text": lines[1] if len(lines) > 1 else None,
                "portal_location": a.attributes.get("data-portal-location"),
                "portal_remote": a.attributes.get("data-portal-remote-location"),
            }
        if not cards:  # other Freshteam theme: plain links; fields then come from the JSON-LD
            for a in tree.css("a[href^='/jobs/']"):
                m = _ID.match(a.attributes.get("href") or "")
                if m and m[1] not in cards and "/" in (a.attributes.get("href") or "")[6:]:
                    cards[m[1]] = {"id": m[1], "url": base + a.attributes["href"]}
        if not cards and "job-list" not in r.text and "Open Positions" not in r.text:
            raise AdapterError(f"no job list found on {base}/jobs (page layout changed?)")
        out = []
        for i, card in enumerate(cards.values(), 1):
            progress.stage(f"fetching job pages {i}/{len(cards)}")
            d = await client.get_html(card["url"])
            post = job_posting(d.text) if d.status_code == 200 else None
            out.append(RawJob(source_id=card["id"], source_url=card["url"], listing=card,
                              detail=post))  # fmt: skip
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        c, p = raw.listing, raw.detail or {}
        # card text ("Mumbai, Maharashtra"); some cards only carry data-portal-location
        loc = parse_location(clean(c.get("location")) or clean(c.get("portal_location")),
                             "remote" if c.get("portal_remote") == "true" else None)  # fmt: skip
        if loc.raw is None and p:  # theme without location cards: use the JSON-LD address
            loc = parse_location(posting_location(p))
        if loc.country is None and c.get("portal_location"):
            loc.country = parse_location(c["portal_location"]).country
        html = unescape_html(p.get("description")) if p.get("description") else None
        etype = p.get("employmentType") if isinstance(p.get("employmentType"), str) else None
        return Job(
            job_id=c["id"],
            company_name=company.name,
            role_title=clean(p.get("title")) or clean(c.get("title")),
            posted_date=parse_date(p.get("datePosted")),
            posted_date_raw=clean(p.get("datePosted")),
            closing_date=parse_date(p.get("validThrough")),
            closing_date_raw=clean(p.get("validThrough")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(etype or clean(c.get("job_type_text"))),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="Freshteam",
            source_url=raw.source_url,
        )
