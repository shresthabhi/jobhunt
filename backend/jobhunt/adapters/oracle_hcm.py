"""Oracle HCM Recruiting Cloud (Candidate Experience) REST API.

Token: "{host}|{siteNumber}" (a vanity site code such as "TejasNetworks" is accepted too).

List:   GET https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions
            ?onlyData=true&expand=requisitionList.secondaryLocations
            &finder=findReqs;siteNumber={site},facetsList=LOCATIONS,limit=N,offset=K,
                    [locationId={geographyId},]sortBy=POSTING_DATES_DESC
        -> items[0].TotalJobsCount, items[0].requisitionList[], items[0].locationsFacet[]
Detail: GET .../recruitingCEJobRequisitionDetails?expand=all&onlyData=true
            &finder=ById;Id="{Id}",siteNumber={site}
Job page: https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{Id}

Country filter (config.yaml scrape.countries): the LOCATIONS facet value named exactly like the
country, applied as `locationId=`. The facet only returns the top ~10 values, so when the country
is missing there we ask the API to search the facet values for it
(`userTargetFacetName=LOCATIONS,userTargetFacetInputTerm={country}`); if it is still absent, the
board has no jobs in that country.
"""

from __future__ import annotations

import re
from urllib.parse import quote

from jobhunt.adapters.base import (
    COUNTRIES,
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
    workplace_from_text,
)  # fmt: skip
from jobhunt.crawl.polite import PoliteClient
from jobhunt.settings import load_user_config

PAGE = 100
_API = "hcmRestApi/resources/latest"
_WORKPLACE_CODES = {"ORA_REMOTE": "remote", "ORA_HYBRID": "hybrid", "ORA_ON_SITE": "onsite"}


def _host_site(company: CompanyRef) -> tuple[str, str] | None:
    if company.board_token and company.board_token.count("|") == 1:
        host, site = company.board_token.split("|")
        if host and site:
            return host, site
    ep = company.api_endpoint or ""
    m = re.match(r"https://([^/]+)/hcmRestApi/.*?siteNumber=([^,&;]+)", ep)
    return (m[1], m[2]) if m else None


class OracleHCMAdapter:
    name = "oracle_hcm"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Oracle HCM" and _host_site(company) is not None

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        hs = _host_site(company)
        if hs is None:
            raise AdapterError("no Oracle HCM host|siteNumber token")
        host, site = hs
        countries = (load_user_config().get("scrape") or {}).get("countries") or []
        list_url = f"https://{host}/{_API}/recruitingCEJobRequisitions"

        async def page(offset: int, extra: str = "") -> dict:
            finder = (
                f"findReqs;siteNumber={site},facetsList=LOCATIONS,limit={PAGE},offset={offset},"
                f"{extra}sortBy=POSTING_DATES_DESC"
            )
            url = (
                f"{list_url}?onlyData=true&expand=requisitionList.secondaryLocations"
                f"&finder={finder}"
            )
            r = await client.get(url)
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {url}")
            items = r.json().get("items") or []
            if not items:
                raise AdapterError(f"no search result object from {url}")
            return items[0]

        async def all_pages(extra: str = "", first: dict | None = None) -> tuple[int, list]:
            first = first or await page(0, extra)
            total = first.get("TotalJobsCount") or 0
            reqs = list(first.get("requisitionList") or [])
            offset = PAGE
            while offset < total:
                batch = (await page(offset, extra)).get("requisitionList") or []
                if not batch:
                    break
                reqs += batch
                offset += PAGE
            return total, reqs

        first = await page(0)
        board_total = first.get("TotalJobsCount") or 0
        if countries:
            facet_ids: list[tuple[str, int]] = []
            for country in countries:
                fid = self._facet_id(first, country)
                if fid is None:
                    term = quote(country, safe="")
                    targeted = await page(
                        0, f"userTargetFacetName=LOCATIONS,userTargetFacetInputTerm={term},"
                    )
                    fid = self._facet_id(targeted, country)
                if fid is not None:
                    facet_ids.append((country, fid))
            postings: dict[str, dict] = {}
            counts = []
            for country, fid in facet_ids:
                total, reqs = await all_pages(f"locationId={fid},")
                counts.append(f"{country}={total}")
                for p in reqs:
                    postings.setdefault(str(p.get("Id")), p)
            missing = [c for c in countries if c not in dict(facet_ids)]
            note = f"location facet {', '.join(counts) or 'none'} of {board_total} on board"
            if missing:
                note += f"; no location facet for {missing} (no jobs there)"
            reqs = list(postings.values())
        else:
            _, reqs = await all_pages(first=first)
            note = f"no country filter configured; {board_total} jobs listed"
        self.last_note = note

        out = []
        for p in reqs:
            jid = clean(p.get("Id"))
            if not jid:
                continue
            page_url = f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{jid}"
            if jid in company.known_ids:  # description already stored: no detail request
                out.append(known_job(jid, page_url, p))
                continue
            detail = None
            d_url = (
                f"https://{host}/{_API}/recruitingCEJobRequisitionDetails?expand=all"
                f'&onlyData=true&finder=ById;Id="{jid}",siteNumber={site}'
            )
            d = await client.get(d_url, detail=True)
            if d.status_code == 200:
                items = d.json().get("items") or []
                detail = items[0] if items else None
            out.append(
                RawJob(
                    source_id=jid,
                    source_url=page_url,
                    listing=p,
                    detail=detail,
                )
            )
        return out

    @staticmethod
    def _facet_id(search: dict, country: str) -> int | None:
        for f in search.get("locationsFacet") or []:
            if (f.get("Name") or "").strip().lower() == country.strip().lower() and f.get("Id"):
                return f["Id"]
        return None

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        d = raw.detail or {}

        def get(key: str):
            v = d.get(key)
            return v if v not in (None, "") else p.get(key)

        secondary = [s.get("Name") for s in (get("secondaryLocations") or []) if s.get("Name")]
        locs = [get("PrimaryLocation"), *secondary]
        loc_raw = "; ".join(dict.fromkeys(x for x in locs if x)) or None
        code = get("WorkplaceTypeCode")
        workplace = (
            _WORKPLACE_CODES.get(code or "")
            or normalize_workplace(get("WorkplaceType"))
            or workplace_from_text(get("WorkplaceType"))
        )
        loc = parse_location(loc_raw, workplace)
        cc = (get("PrimaryLocationCountry") or "").lower()
        if loc.country is None and len(cc) == 2 and cc in COUNTRIES:
            loc.country = COUNTRIES[cc]

        parts = [
            d.get(k)
            for k in (
                "ExternalDescriptionStr",
                "ExternalResponsibilitiesStr",
                "ExternalQualificationsStr",
                "OrganizationDescriptionStr",
                "CorporateDescriptionStr",
            )
        ]
        html = "\n".join(x for x in parts if x and x.strip()) or None
        if html is None and p.get("ShortDescriptionStr"):
            html = p["ShortDescriptionStr"]

        posted_raw = d.get("ExternalPostedStartDate") or p.get("PostedDate")
        closing_raw = d.get("ExternalPostedEndDate") or p.get("PostingEndDate")
        return Job(
            job_id=raw.source_id,
            company_name=company.name,
            role_title=clean(get("Title")),
            department=clean(get("Department") or get("Organization")),
            posted_date=parse_date(posted_raw),
            posted_date_raw=posted_raw,
            closing_date=parse_date(closing_raw),
            closing_date_raw=closing_raw,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(get("JobSchedule") or get("JobType")),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="Oracle HCM",
            source_url=raw.source_url,
        )
