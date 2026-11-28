"""Workday CXS API.

List:   POST https://{host}/wday/cxs/{tenant}/{site}/jobs  {"appliedFacets", "limit"<=20, "offset"}
Detail: GET  https://{host}/wday/cxs/{tenant}/{site}{externalPath}  -> jobPostingInfo

Country filter (config.yaml scrape.countries): a country facet if the board has one, otherwise
the location facet values that name the country (or, for India, a known Indian city).
"""

from __future__ import annotations

import re

from jobhunt.adapters.base import (
    INDIAN_CITIES,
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
from jobhunt.settings import load_user_config

PAGE = 20


def _facet_filter(facets: list[dict], countries: list[str]) -> tuple[dict, str]:
    """Return (appliedFacets, note)."""
    if not countries:
        return {}, "no country filter configured"
    wanted = [c.lower() for c in countries]
    country_rx = re.compile(r"\b(" + "|".join(map(re.escape, wanted)) + r")\b", re.I)
    city_rx = (
        re.compile(r"\b(" + "|".join(map(re.escape, INDIAN_CITIES)) + r")\b", re.I)
        if "india" in wanted
        else None
    )

    def flat(fs):
        for f in fs:
            for v in f.get("values", []):
                if "values" in v:
                    yield from flat([v])
                else:
                    yield f.get("facetParameter"), v

    values = list(flat(facets))
    country_vals = [
        (p, v) for p, v in values
        if p and "country" in p.lower() and (v.get("descriptor") or "").lower() in wanted
    ]  # fmt: skip
    if country_vals:
        out: dict[str, list[str]] = {}
        for p, v in country_vals:
            out.setdefault(p, []).append(v["id"])
        return out, f"country facet {list(out)}"
    loc_vals = [
        (p, v) for p, v in values
        if p and "location" in p.lower() and v.get("id")
        and (country_rx.search(v.get("descriptor") or "")
             or (city_rx and city_rx.search(v.get("descriptor") or "")))
    ]  # fmt: skip
    if loc_vals:
        out = {}
        for p, v in loc_vals:
            out.setdefault(p, []).append(v["id"])
        n = sum(len(x) for x in out.values())
        return out, f"{n} location facet values matching {countries}"
    return {}, f"no facet for {countries}; fetched all locations"


class WorkdayAdapter:
    name = "workday"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Workday" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        host, tenant, site = company.board_token.split("|")
        base = f"https://{host}/wday/cxs/{tenant}/{site}"
        countries = (load_user_config().get("scrape") or {}).get("countries") or []

        async def page(offset: int, facets: dict) -> dict:
            body = {"appliedFacets": facets, "limit": PAGE, "offset": offset, "searchText": ""}
            r = await client.post(f"{base}/jobs", json_body=body)
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from POST {base}/jobs")
            return r.json()

        first = await page(0, {})
        applied, note = _facet_filter(first.get("facets") or [], countries)
        if applied:
            first = await page(0, applied)
        total = first.get("total") or 0
        postings = list(first.get("jobPostings") or [])
        offset = PAGE
        while offset < total:
            nxt = await page(offset, applied)
            batch = nxt.get("jobPostings") or []
            if not batch:
                break
            postings += batch
            offset += PAGE
        self.partial = len(postings) < total
        self.last_note = f"{note}; {total} jobs listed" + (
            f"; only {len(postings)} returned" if self.partial else ""
        )

        out = []
        for p in postings:
            path = p.get("externalPath")
            detail = None
            if path:
                d = await client.get(f"{base}{path}")
                if d.status_code == 200:
                    detail = d.json()
            info = (detail or {}).get("jobPostingInfo") or {}
            jid = info.get("jobReqId") or (p.get("bulletFields") or [None])[0] or path
            out.append(
                RawJob(
                    source_id=jid,
                    source_url=info.get("externalUrl")
                    or (f"https://{host}/{site}{path}" if path else None),
                    listing=p,
                    detail=detail,
                )
            )
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        info = (raw.detail or {}).get("jobPostingInfo") or {}
        locs = [info.get("location")] + list(info.get("additionalLocations") or [])
        loc_raw = "; ".join(x for x in locs if x) or p.get("locationsText")
        loc = parse_location(loc_raw, normalize_workplace(info.get("remoteType")))
        country = (info.get("jobRequisitionLocation") or {}).get("country") or {}
        loc.country = loc.country or clean(country.get("descriptor"))
        html = info.get("jobDescription")
        return Job(
            job_id=raw.source_id,
            company_name=company.name,
            role_title=clean(info.get("title") or p.get("title")),
            # startDate = the date the posting went live; listing's "Posted N Days Ago" not used
            posted_date=parse_date(info.get("startDate")),
            posted_date_raw=info.get("startDate") or p.get("postedOn"),
            closing_date=parse_date(info.get("endDate")),
            closing_date_raw=info.get("endDate"),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(info.get("timeType") or p.get("timeType")),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=info.get("externalUrl") or raw.source_url,
            source_platform="Workday",
            source_url=raw.source_url,
        )
