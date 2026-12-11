"""PyjamaHR: public api.pyjamahr.com/api/career/jobs/?company_uuid=.. (paged via `next`) plus
/api/career/jobs/{id}/?company_uuid=.. for the description.

company_uuid comes from the discovered api_endpoint / careers_url. Public job pages live at
jobs.pyjamahr.com/{company page slug}/{job slug}; the company page slug isn't in the API, so it
is supplied as board_token (override). Without it, source_url falls back to the careers page.
`created_at` is a creation time, not a publish time, so posted_date stays null; salary is used
only when the job marks it visible.
"""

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
    parse_location,
)  # fmt: skip
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient

API = "https://api.pyjamahr.com/api/career/jobs"
MAX_PAGES = 50
_UUID = re.compile(r"company_uuid=([A-Za-z0-9]+)")


def company_uuid(company: CompanyRef) -> str | None:
    for s in (company.api_endpoint, company.careers_url):
        if s and (m := _UUID.search(s)):
            return m[1]
    return None


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


class PyjamaHRAdapter:
    name = "pyjamahr"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "PyjamaHR" and company_uuid(company) is not None

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        uuid = company_uuid(company)
        url: str | None = f"{API}/?company_uuid={uuid}"
        listing: list[dict] = []
        total = None
        for _ in range(MAX_PAGES):
            if not url:
                break
            r = await client.get(url)
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {url}")
            d = r.json()
            total = d.get("count")
            listing += d.get("results") or []
            url = d.get("next")
        else:
            raise AdapterError(f"more than {MAX_PAGES} pages for company_uuid={uuid} (partial)")
        if total is not None and len(listing) < total:
            raise AdapterError(f"got {len(listing)} of {total} jobs (partial)")
        careers = f"https://app.pyjamahr.com/careers?company_uuid={uuid}"
        out = []
        for i, j in enumerate(listing, 1):
            src = (f"https://jobs.pyjamahr.com/{company.board_token}/{j['slug']}"
                   if company.board_token and j.get("slug") else careers)  # fmt: skip
            if str(j["id"]) in company.known_ids:  # description stored: no detail request
                out.append(known_job(str(j["id"]), src, j))
                continue
            progress.stage(f"fetching job details {i}/{len(listing)}")
            dr = await client.get(f"{API}/{j['id']}/?company_uuid={uuid}", detail=True)
            detail = dr.json() if dr.status_code == 200 else None
            out.append(RawJob(source_id=str(j["id"]), source_url=src, listing=j, detail=detail))
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        j, d = raw.listing, raw.detail or {}

        def get(k):
            v = d.get(k)
            return v if v not in (None, "") else j.get(k)

        loc = parse_location(clean(get("location")), normalize_workplace(get("workplace_type")))
        if loc.country is None:
            loc.country = clean(get("country"))
        lo, hi = _num(get("min_experience")), _num(get("max_experience"))
        exp_raw = f"{get('min_experience')}-{get('max_experience')} years" if (
            lo is not None or hi is not None) else None  # fmt: skip
        html = d.get("description") or None
        return Job(
            job_id=raw.source_id or "",
            company_name=company.name,
            role_title=clean(get("title")),
            department=clean(get("department_name")),
            closing_date=parse_date(d.get("valid_through")),
            closing_date_raw=clean(d.get("valid_through")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(clean(d.get("job_type"))),
            experience_raw=exp_raw,
            experience_min_years=lo,
            experience_max_years=hi,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=f"{raw.source_url}/apply"
            if "jobs.pyjamahr.com" in (raw.source_url or "")
            else raw.source_url,
            source_platform="PyjamaHR",
            source_url=raw.source_url,
        )
