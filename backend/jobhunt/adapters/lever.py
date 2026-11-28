"""Lever: GET api.lever.co/v0/postings/{token}?mode=json (paged with skip/limit)."""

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

PAGE = 100


class LeverAdapter:
    name = "lever"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Lever" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        out: list[RawJob] = []
        skip = 0
        while True:
            url = (
                f"https://api.lever.co/v0/postings/{company.board_token}"
                f"?mode=json&skip={skip}&limit={PAGE}"
            )
            r = await client.get(url)
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {url}")
            page = r.json()
            out += [
                RawJob(source_id=p["id"], source_url=p.get("hostedUrl"), listing=p) for p in page
            ]
            if len(page) < PAGE:
                return out
            skip += PAGE

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        cat = p.get("categories") or {}
        # Lever splits the posting into description + titled lists + closing text
        parts = [p.get("description") or ""]
        for lst in p.get("lists") or []:
            parts.append(f"<h3>{lst.get('text', '')}</h3><ul>{lst.get('content', '')}</ul>")
        parts.append(p.get("additional") or "")
        html = "\n".join(x for x in parts if x) or None
        all_locs = cat.get("allLocations") or []
        loc_raw = cat.get("location") or ("; ".join(all_locs) if all_locs else None)
        loc = parse_location(loc_raw, normalize_workplace(p.get("workplaceType")))
        if loc.country is None and p.get("country") == "IN":
            loc.country = "India"
        sal = p.get("salaryRange") or {}
        return Job(
            job_id=p["id"],
            company_name=company.name,
            role_title=clean(p.get("text")),
            department=clean(cat.get("department")),
            team=clean(cat.get("team")),
            # createdAt (epoch ms) is when the posting was created in Lever
            posted_date=parse_date(p.get("createdAt"), epoch_ms=True),
            posted_date_raw=str(p["createdAt"]) if p.get("createdAt") else None,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(cat.get("commitment")),
            salary_raw=clean(p.get("salaryDescriptionPlain")) or (str(sal) if sal else None),
            salary_min=sal.get("min"),
            salary_max=sal.get("max"),
            salary_currency=sal.get("currency"),
            salary_period=(sal.get("interval") or "").replace("per-", "") or None,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=p.get("applyUrl"),
            source_platform="Lever",
            source_url=p.get("hostedUrl"),
        )
