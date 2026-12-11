"""PeopleStrong candidate portals ({company}.peoplestrong.com/job/joblist).

List:   POST /api/cp/rest/altone/cp/jobs/v1?offset=N&limit=50  body {}  -> {totalRecords, response}
Detail: GET  /api/cp/rest/altone/cp/job/{code}/v2?part=basic,descriprion  -> jobDescription

board_token = portal host. Only fields the public job page shows are used: the detail payload
also carries internal data (salary budget, recruiter names/emails) that is deliberately ignored.
jobPostedDate is the "Posted On" date shown on the page.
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
    parse_date,
    parse_location,
)  # fmt: skip
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient

API = "/api/cp/rest/altone/cp"
PAGE = 50
MAX_PAGES = 40
_EXP = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*years?\s*$", re.I)


class PeopleStrongAdapter:
    name = "peoplestrong"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "PeopleStrong" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        base = f"https://{company.board_token.strip('/')}"
        items: list[dict] = []
        total = None
        for page in range(MAX_PAGES):
            url = f"{base}{API}/jobs/v1?offset={page * PAGE}&limit={PAGE}"
            r = await client.post(url, json_body={})
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {url}")
            d = r.json() or {}
            total = d.get("totalRecords")
            batch = d.get("response") or []
            items += batch
            if len(batch) < PAGE or (total is not None and len(items) >= total):
                break
        else:
            raise AdapterError(f"more than {MAX_PAGES * PAGE} jobs at {base}; stopped (partial)")
        if total is not None and len(items) < total:
            raise AdapterError(f"got {len(items)} of {total} jobs from {base} (partial)")
        out = []
        for i, j in enumerate(items, 1):
            code = (j.get("jobCode") or "").replace("/", "_")
            if not code:
                continue
            src = j.get("jobDetailUrl") or f"{base}/job/detail/{code}"
            if j["jobCode"] in company.known_ids:  # description stored: no detail request
                out.append(known_job(j["jobCode"], src, j))
                continue
            progress.stage(f"fetching job details {i}/{len(items)}")
            dr = await client.get(
                f"{base}{API}/job/{code}/v2?part=basic,descriprion&isReqId=false", detail=True
            )
            resp = (dr.json() or {}).get("response") if dr.status_code == 200 else None
            # keep only public fields from the detail payload
            detail = (
                {k: resp.get(k) for k in ("jobDescription", "employmentType")} if resp else None
            )
            out.append(RawJob(source_id=j["jobCode"], source_url=src, listing=j, detail=detail))
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        j, d = raw.listing, raw.detail or {}
        # hierarchy is country first ("India>Karnataka>Bangalore", or deeper per tenant:
        # "India>South>Andhra Pradesh>Tirupati>..."); take each level only if it is a known
        # state / city, never by position
        raw_loc = clean(j.get("locationHierarchyComplete")) or clean(j.get("locationHierarchy"))
        parts = [p.strip() for p in (raw_loc or "").split(">") if p.strip()]
        loc = parse_location(None)
        loc.raw = raw_loc
        if parts:
            loc.country = parse_location(parts[0]).country or parts[0]
            for p in parts[1:]:
                one = parse_location(p)
                loc.state = loc.state or one.state
                loc.city = loc.city or one.city
        exp = clean(j.get("expRange"))
        m = _EXP.match(exp or "")
        html = d.get("jobDescription") or None
        return Job(
            job_id=raw.source_id or "",
            company_name=company.name,
            role_title=clean(j.get("jobTitle")) or clean(j.get("designation")),
            department=clean(j.get("organizationUnitComplete")),
            posted_date=parse_date(j.get("jobPostedDate")),
            posted_date_raw=clean(j.get("jobPostedDate")),
            closing_date=parse_date(j.get("jobClosureDate")),
            closing_date_raw=clean(j.get("jobClosureDate")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(clean(d.get("employmentType"))),
            experience_raw=exp,
            experience_min_years=float(m[1]) if m else None,
            experience_max_years=float(m[2]) if m else None,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="PeopleStrong",
            source_url=raw.source_url,
        )
