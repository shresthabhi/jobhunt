"""Klimb career sites (jobs.klimb.io/{slug}): public JSON.

First page: GET /ChatBot/getCustomerId/{slug} -> {company, positions, loadMore}
Next pages: GET /{slug}?lastPosId={last position id} -> {jobs: {positions}, showLoadMore}

No posting date is published, so posted_date stays null. Salary is used only as stated
(min/max + "P.A"); no currency is given, so salary_currency stays null.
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
    normalize_employment_type,
    parse_location,
)  # fmt: skip
from jobhunt.crawl.polite import PoliteClient

BASE = "https://jobs.klimb.io"
MAX_PAGES = 50
_SLUG = re.compile(r"klimb\.io/(?:ChatBot/getCustomerId/)?([A-Za-z0-9_-]+)")
_PERIOD = {"p.a": "year", "pa": "year", "per annum": "year", "p.m": "month", "pm": "month"}


def klimb_slug(company: CompanyRef) -> str | None:
    if company.board_token:
        return company.board_token
    m = _SLUG.search(company.api_endpoint or "")
    return m[1] if m else None


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


_ETYPES = {"Full-time", "Part-time", "Contract", "Internship", "Temporary"}


def _etype(v: str | None) -> str | None:
    """positionType mixes employment types ("Permanent") with role kinds
    ("Individual Contributor"); keep it only when it is an employment type."""
    t = normalize_employment_type(v)
    return t if t in _ETYPES else None


class KlimbAdapter:
    name = "klimb"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Klimb" and klimb_slug(company) is not None

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        slug = klimb_slug(company)
        url = f"{BASE}/ChatBot/getCustomerId/{slug}"
        r = await client.get(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        d = r.json()
        positions = list(d.get("positions") or [])
        more = bool(d.get("loadMore"))
        for _ in range(MAX_PAGES):
            if not more or not positions:
                break
            url = f"{BASE}/{slug}?lastPosId={positions[-1]['id']}"
            r = await client.get(url)
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {url} (partial list)")
            d = r.json()
            page = (d.get("jobs") or {}).get("positions") or []
            seen = {p["id"] for p in positions}
            new = [p for p in page if p.get("id") not in seen]
            positions += new
            more = bool(d.get("showLoadMore")) and bool(new)
        else:
            raise AdapterError(f"more than {MAX_PAGES} pages at {BASE}/{slug}; stopped (partial)")
        return [RawJob(source_id=p["id"], source_url=f"{BASE}/{slug}/{p['id']}", listing=p)
                for p in positions if p.get("id")]  # fmt: skip

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        lo = p.get("location") or {}
        loc_raw = clean(lo.get("searchText")) or clean(
            (lo.get("gPlace") or {}).get("formatted_address")
        )
        loc = parse_location(loc_raw)
        exp = p.get("expRange") or {}
        e_lo, e_hi = _num(exp.get("minimum")), _num(exp.get("maximum"))
        exp_raw = (f"{exp.get('minimum', '?')}-{exp.get('maximum', '?')} years"
                   if e_lo is not None or e_hi is not None else None)  # fmt: skip
        sal = p.get("salary") or {}
        s_lo, s_hi = _num(sal.get("minimum")), _num(sal.get("maximum"))
        sal_type = clean(p.get("salType"))
        sal_raw = None
        if s_lo is not None or s_hi is not None:
            sal_raw = (
                f"{sal.get('minimum', '?')} - {sal.get('maximum', '?')} {sal_type or ''}".strip()
            )
        html = p.get("description") or None
        return Job(
            job_id=p["id"],
            company_name=company.name,
            role_title=clean(p.get("title")),
            department=clean(p.get("department")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=_etype(clean(p.get("positionType"))),
            experience_raw=exp_raw,
            experience_min_years=e_lo,
            experience_max_years=e_hi,
            salary_raw=sal_raw,
            salary_min=s_lo,
            salary_max=s_hi,
            salary_period=_PERIOD.get((sal_type or "").lower()) if sal_raw else None,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=f"{raw.source_url}/apply",
            source_platform="Klimb",
            source_url=raw.source_url,
        )
