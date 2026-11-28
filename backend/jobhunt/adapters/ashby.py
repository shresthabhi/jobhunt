"""Ashby: GET api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true."""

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


class AshbyAdapter:
    name = "ashby"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Ashby" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        url = (
            f"https://api.ashbyhq.com/posting-api/job-board/{company.board_token}"
            "?includeCompensation=true"
        )
        r = await client.get(url)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        return [
            RawJob(source_id=j["id"], source_url=j.get("jobUrl"), listing=j)
            for j in r.json().get("jobs", [])
            if j.get("isListed", True)
        ]

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        j = raw.listing
        locs = [j.get("location")] + [
            s.get("location") for s in j.get("secondaryLocations") or [] if isinstance(s, dict)
        ]
        loc_raw = "; ".join(x for x in locs if x) or None
        workplace = normalize_workplace(j.get("workplaceType")) or (
            "remote" if j.get("isRemote") else None
        )
        loc = parse_location(loc_raw, workplace)
        addr = ((j.get("address") or {}).get("postalAddress")) or {}
        loc.country = loc.country or clean(addr.get("addressCountry"))
        loc.city = loc.city or clean(addr.get("addressLocality"))
        loc.state = loc.state or clean(addr.get("addressRegion"))
        comp = j.get("compensation") or {}
        sal_raw = comp.get("scrapeableCompensationSalarySummary") or comp.get(
            "compensationTierSummary"
        )
        sal_min = sal_max = currency = period = None
        for tier in comp.get("summaryComponents") or []:
            if tier.get("compensationType") == "Salary":
                sal_min, sal_max = tier.get("minValue"), tier.get("maxValue")
                currency = tier.get("currencyCode")
                period = (tier.get("interval") or "").replace("1 ", "").lower() or None
                break
        return Job(
            job_id=j["id"],
            company_name=company.name,
            role_title=clean(j.get("title")),
            department=clean(j.get("department")),
            team=clean(j.get("team")),
            posted_date=parse_date(j.get("publishedAt")),
            posted_date_raw=j.get("publishedAt"),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(j.get("employmentType")),
            salary_raw=clean(sal_raw),
            salary_min=sal_min,
            salary_max=sal_max,
            salary_currency=currency,
            salary_period=period,
            description_html=j.get("descriptionHtml"),
            description_text=clean(j.get("descriptionPlain"))
            or html_to_text(j.get("descriptionHtml")),
            apply_url=j.get("applyUrl"),
            source_platform="Ashby",
            source_url=j.get("jobUrl"),
        )
