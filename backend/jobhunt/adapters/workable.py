"""Workable: widget list (apply.workable.com/api/v1/widget/accounts/{token}) + v2 job detail."""

from __future__ import annotations

import re

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    known_job,
    normalize_employment_type,
    normalize_workplace,
    parse_date,
    parse_experience,
    parse_location,
)  # fmt: skip
from jobhunt.crawl.polite import PoliteClient

TYPE = {"full": "Full-time", "part": "Part-time", "contract": "Contract", "temporary": "Temporary",
        "internship": "Internship"}  # fmt: skip


class WorkableAdapter:
    name = "workable"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Workable" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        token = company.board_token
        url = f"https://apply.workable.com/api/v1/widget/accounts/{token}"
        r = await client.get(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        listing = r.json().get("jobs", [])
        slug = token
        if token.isdigit() and listing:
            # numeric widget id: the job page's canonical link names the real account slug
            page = await client.get_html(f"https://apply.workable.com/j/{listing[0]['shortcode']}")
            m = re.search(r"apply\.workable\.com/([a-z0-9-]+)/j/", page.text)
            slug = m[1] if m else token
        out = []
        for j in listing:
            if j["shortcode"] in company.known_ids:  # description stored: no detail request
                out.append(known_job(j["shortcode"], j.get("url"), j))
                continue
            detail = None
            d = await client.get(
                f"https://apply.workable.com/api/v2/accounts/{slug}/jobs/{j['shortcode']}",
                detail=True,
            )
            if d.status_code == 200:
                detail = d.json()
            out.append(
                RawJob(source_id=j["shortcode"], source_url=j.get("url"), listing=j, detail=detail)
            )
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        j, d = raw.listing, raw.detail or {}
        html_parts = [d.get("description"), d.get("requirements"), d.get("benefits")]
        html = "\n".join(x for x in html_parts if x) or None
        loc_raw = (
            ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x) or None
        )
        workplace = normalize_workplace(d.get("workplace")) or (
            "remote" if j.get("telecommuting") or d.get("remote") else None
        )
        loc = parse_location(loc_raw, workplace)
        loc.city = loc.city or clean(j.get("city"))
        loc.state = loc.state or clean(j.get("state"))
        loc.country = loc.country or clean(j.get("country"))
        dept = j.get("department") or (d.get("department") or [None])[0]
        exp_raw, lo, hi = parse_experience(j.get("title"), html_to_text(html))
        posted = d.get("published") or j.get("published_on")
        return Job(
            job_id=j["shortcode"],
            company_name=company.name,
            role_title=clean(j.get("title")),
            department=clean(dept),
            posted_date=parse_date(posted),
            posted_date_raw=posted,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=TYPE.get(d.get("type"))
            or normalize_employment_type(j.get("employment_type")),
            experience_raw=exp_raw,  # Workable's "experience" field is a seniority level, not years
            experience_min_years=lo,
            experience_max_years=hi,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=j.get("application_url"),
            source_platform="Workable",
            source_url=j.get("url"),
        )
