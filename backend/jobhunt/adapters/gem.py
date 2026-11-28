"""Gem job boards: public api.gem.com/job_board/v0/{board}/job_posts/ (one call, full content)."""

from __future__ import annotations

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    normalize_employment_type,
    normalize_workplace,
    parse_date,
    parse_location,
)  # fmt: skip
from jobhunt.crawl.polite import PoliteClient


class GemAdapter:
    name = "gem"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Gem" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        url = f"https://api.gem.com/job_board/v0/{company.board_token}/job_posts/"
        r = await client.get(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        data = r.json()
        if not isinstance(data, list):
            raise AdapterError(f"unexpected response shape from {url}")
        return [RawJob(source_id=p["id"], source_url=p.get("absolute_url"), listing=p)
                for p in data]  # fmt: skip

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        offices = [((o.get("location") or {}).get("name") or o.get("name")) for o in
                   p.get("offices") or []]  # fmt: skip
        offices = [o for o in offices if o]
        loc_raw = (p.get("location") or {}).get("name") or ("; ".join(offices) or None)
        loc = parse_location(loc_raw, normalize_workplace(p.get("location_type")))
        if len(offices) > 1:
            loc.raw = "; ".join(offices)
        depts = [d.get("name") for d in p.get("departments") or [] if d.get("name")]
        html = p.get("content") or None
        return Job(
            job_id=p["id"],
            company_name=company.name,
            role_title=clean(p.get("title")),
            department=clean(", ".join(depts)) if depts else None,
            # first_published_at is when the post went public (created_at is draft creation)
            posted_date=parse_date(p.get("first_published_at")),
            posted_date_raw=p.get("first_published_at"),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(clean(p.get("employment_type"))),
            description_html=html,
            description_text=clean(p.get("content_plain")) or html_to_text(html),
            apply_url=p.get("absolute_url"),
            source_platform="Gem",
            source_url=p.get("absolute_url"),
        )
