"""Recruiterflow career pages (recruiterflow.com/{company}/jobs).

The list is inline JSON (`window.jobsList = {"department": [[name, [jobs]], ...]}`); each job
page (recruiterflow.com/{company}/jobs/{id}) carries JobPosting JSON-LD with the description and
datePosted.
"""

from __future__ import annotations

import json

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
from jobhunt.adapters.schema_org import job_posting, posting_location
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient

BASE = "https://recruiterflow.com"
_MARK = "window.jobsList ="


def parse_jobs_list(html: str) -> list[dict] | None:
    i = html.find(_MARK)
    if i < 0:
        return None
    data, _ = json.JSONDecoder().raw_decode(html[i + len(_MARK) :].lstrip())
    out = []
    for dept, jobs in data.get("department") or []:
        for j in jobs or []:
            out.append({**j, "department": dept})
    return out


class RecruiterflowAdapter:
    name = "recruiterflow"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Recruiterflow" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        url = f"{BASE}/{company.board_token}/jobs"
        r = await client.get_html(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        jobs = parse_jobs_list(r.text)
        if jobs is None:
            raise AdapterError(f"no window.jobsList on {url} (page layout changed?)")
        out = []
        for i, j in enumerate(jobs, 1):
            progress.stage(f"fetching job pages {i}/{len(jobs)}")
            src = f"{BASE}/{j['apply_link']}" if j.get("apply_link") else f"{url}/{j['job_id']}"
            d = await client.get_html(src)
            post = job_posting(d.text) if d.status_code == 200 else None
            out.append(RawJob(source_id=str(j["job_id"]), source_url=src, listing=j, detail=post))
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        j, p = raw.listing, raw.detail or {}
        # list "details" is the location as shown on the card; JSON-LD address as fallback
        loc = parse_location(clean(j.get("details")) or posting_location(p),
                             normalize_workplace(j.get("remote_type")))  # fmt: skip
        html = p.get("description") or None
        return Job(
            job_id=raw.source_id or "",
            company_name=company.name,
            role_title=clean(j.get("job_name")) or clean(p.get("title")),
            department=clean(j.get("department")),
            posted_date=parse_date(p.get("datePosted")),
            posted_date_raw=clean(p.get("datePosted")),
            closing_date=parse_date(p.get("validThrough")),
            closing_date_raw=clean(p.get("validThrough")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(clean(j.get("employment_type"))),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="Recruiterflow",
            source_url=raw.source_url,
        )
