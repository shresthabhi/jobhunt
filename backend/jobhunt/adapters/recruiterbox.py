"""Trakstar Hire (formerly Recruiterbox): public jsapi.recruiterbox.com/v1/openings?client_name=..

The openings API has no posting date, so posted_date stays null.
"""

from __future__ import annotations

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
from jobhunt.crawl.polite import PoliteClient

PAGE = 50
MAX_PAGES = 40


class RecruiterboxAdapter:
    name = "recruiterbox"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Trakstar Hire" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        out: list[RawJob] = []
        total = None
        for page in range(MAX_PAGES):
            url = (
                "https://jsapi.recruiterbox.com/v1/openings"
                f"?client_name={company.board_token}&offset={page * PAGE}&limit={PAGE}"
            )
            r = await client.get(url)
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {url}")
            d = r.json()
            total = (d.get("meta") or {}).get("total")
            objs = d.get("objects") or []
            out += [RawJob(source_id=o["id"], source_url=o.get("hosted_url"), listing=o)
                    for o in objs]  # fmt: skip
            if len(objs) < PAGE or (total is not None and len(out) >= total):
                break
        else:
            raise AdapterError(f"more than {MAX_PAGES * PAGE} openings; stopped (partial)")
        if total is not None and len(out) < total:
            raise AdapterError(f"got {len(out)} of {total} openings (partial)")
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        o = raw.listing
        lo = o.get("location") or {}
        parts = [clean(lo.get(k)) for k in ("city", "state", "country")]
        # allows_remote only says remote is permitted, not that the job is remote: not mapped
        loc = parse_location(", ".join(p for p in parts if p) or None)
        # the API gives the parts separately; use them as stated
        loc.city = clean(lo.get("city")) or loc.city
        loc.state = clean(lo.get("state")) or loc.state
        loc.country = clean(lo.get("country")) or loc.country
        html = o.get("description") or None
        return Job(
            job_id=o["id"],
            company_name=company.name,
            role_title=clean(o.get("title")),
            team=clean(o.get("team")),
            closing_date=parse_date(o.get("close_date")),
            closing_date_raw=clean(o.get("close_date")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(clean(o.get("position_type"))),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=o.get("hosted_url"),
            source_platform="Trakstar Hire",
            source_url=o.get("hosted_url"),
        )
