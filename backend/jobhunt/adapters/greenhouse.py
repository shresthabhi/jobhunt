"""Greenhouse: GET boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true (one call)."""

from __future__ import annotations

import re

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
    unescape_html,
)  # fmt: skip
from jobhunt.crawl.polite import PoliteClient


class GreenhouseAdapter:
    name = "greenhouse"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Greenhouse" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{company.board_token}/jobs?content=true"
        r = await client.get(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        return [
            RawJob(source_id=str(j["id"]), source_url=j.get("absolute_url"), listing=j)
            for j in r.json().get("jobs", [])
        ]

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        j = raw.listing
        depts = [d.get("name") for d in j.get("departments") or [] if d.get("name")]
        meta = {m.get("name"): m.get("value") for m in j.get("metadata") or []}
        loc_name = (j.get("location") or {}).get("name")
        loc = parse_location(loc_name)
        if loc.city is None and loc.country is None:
            # location.name is sometimes only a work model ("Hybrid"); some boards put the
            # place in a custom field such as "Job Posting Location"
            v = next((v for k, v in meta.items() if k and re.search(r"location", k, re.I)), None)
            place = "; ".join(x for x in v if isinstance(x, str)) if isinstance(v, list) else v
            if isinstance(place, str) and place.strip():
                wp = loc.workplace_type or normalize_workplace(loc_name)
                loc = parse_location(place, wp)
        html = unescape_html(j.get("content"))
        emp = next((v for k, v in meta.items() if k and "employment type" in k.lower()), None)
        return Job(
            job_id=str(j["id"]),
            company_name=company.name,
            role_title=clean(j.get("title")),
            department=depts[0] if depts else None,
            # first_published = when the post went live; updated_at is NOT a posting date
            posted_date=parse_date(j.get("first_published")),
            posted_date_raw=j.get("first_published"),
            closing_date=parse_date(j.get("application_deadline")),
            closing_date_raw=j.get("application_deadline"),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(emp) if isinstance(emp, str) else None,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=j.get("absolute_url"),
            source_platform="Greenhouse",
            source_url=j.get("absolute_url"),
        )
