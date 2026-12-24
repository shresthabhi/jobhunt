"""Zwayam career sites (careers.{company}.com/{company}/): public.zwayam.com/jobs/search.

POST form: domain={career site host}, filterCri={"paginationStartNo": N, ...}; 10 jobs per call,
`hasMoreData` / `totalCount` for paging. board_token = "{career host}/{path}" e.g.
"careers.coforge.com/coforge" (the path is only used to build public job URLs).

Dates: Zwayam exposes creation / approval / modification times but no labelled posting date,
so posted_date stays null. `mediumDescription` (HTML) is sometimes cut at 300 characters, so the
full plain text (`mediumDescriptionWithoutHtml`) is the description, and the HTML is kept only
when it isn't truncated. When a job has no medium description fields at all, the description is
in `shortDescription` (seen on Practo).
"""

from __future__ import annotations

import ast
import json

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    parse_location,
)  # fmt: skip
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient

API = "https://public.zwayam.com/jobs/search"
MAX_PAGES = 1000  # only a loop guard; the API itself stops at job 10,000


def _site(company: CompanyRef) -> tuple[str, str] | None:
    if not company.board_token:
        return None
    host, _, path = company.board_token.strip("/").partition("/")
    return host, path


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "", "None") else None
    except (TypeError, ValueError):
        return None


def _records(v) -> list[dict]:
    """jobLocationRecord arrives as a JSON- or Python-literal list string, or a list."""
    if isinstance(v, list):
        return [x for x in v if isinstance(x, dict)]
    if isinstance(v, str) and v.strip().startswith("["):
        for parse in (json.loads, ast.literal_eval):
            try:
                out = parse(v)
                return [x for x in out if isinstance(x, dict)]
            except (ValueError, SyntaxError):
                continue
    return []


class ZwayamAdapter:
    name = "zwayam"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Zwayam" and _site(company) is not None

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        host, path = _site(company)  # type: ignore[misc]
        items: list[dict] = []
        seen: set[str] = set()
        total = None
        for page in range(MAX_PAGES):
            crit = {"paginationStartNo": len(items), "selectedCall": "sort",
                    "sortCriteria": {"name": "modifiedDate", "isAscending": False},
                    "anyOfTheseWords": ""}  # fmt: skip
            progress.stage(f"fetching job list page {page + 1}")
            r = await client.post(API, form={"filterCri": json.dumps(crit), "domain": host})
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {API} (domain {host})")
            d = (r.json() or {}).get("data") or {}
            total = d.get("totalCount", total)
            batch = [x.get("_source") or {} for x in d.get("data") or []]
            new = [s for s in batch if s.get("id") and s["id"] not in seen]
            seen.update(s["id"] for s in new)
            items += new
            if not new or not d.get("hasMoreData"):
                break
        else:
            raise AdapterError(f"more than {MAX_PAGES} pages for {host}; stopped (partial)")
        if total is not None and len(items) < int(total):
            raise AdapterError(f"got {len(items)} of {total} jobs from {host} (partial)")
        base = f"https://{host}/{path}/jobview/" if path else f"https://{host}/jobview/"
        return [RawJob(source_id=str(s["id"]),
                       source_url=base + s["jobUrl"] if s.get("jobUrl") else f"https://{host}/",
                       listing=s) for s in items]  # fmt: skip

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        s = raw.listing
        recs = _records(s.get("jobLocationRecord"))
        loc_raw = clean(s.get("location")) or clean(s.get("locAgg"))
        # custom fields like text2="Onsite" are unlabelled (IT "onsite" = client site): not mapped
        loc = parse_location(loc_raw)
        if recs:  # structured city/country, as stated
            countries = {clean(x.get("country")) for x in recs} - {None}
            if len(countries) == 1:
                loc.country = countries.pop()
            if len(recs) == 1 and clean(recs[0].get("city")):
                loc.city = clean(recs[0]["city"])
        text = clean(s.get("mediumDescriptionWithoutHtml"))
        html = s.get("mediumDescription") or None
        if html and text and len(html_to_text(html) or "") < 0.9 * len(text):
            html = None  # truncated HTML: keep only the full plain text
        if not text and not html and not any(k.startswith("mediumDescription") for k in s):
            # some tenants (e.g. Practo) send no medium description at all and put the whole
            # description in shortDescription; elsewhere shortDescription is only a teaser
            html = s.get("shortDescription") or None
        lo = _num(s.get("minYearOfExperience") or s.get("minYrsOfExperience"))
        hi = _num(s.get("maxYearOfExperience") or s.get("maxYrsOfExperience"))
        return Job(
            job_id=raw.source_id or "",
            company_name=company.name,
            role_title=clean(s.get("jobTitle")),
            department=clean(s.get("departmentName")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            experience_raw=clean(s.get("yrsOfExperience"))
            if lo is not None or hi is not None
            else None,
            experience_min_years=lo,
            experience_max_years=hi,
            description_html=html,
            description_text=text or html_to_text(html),
            apply_url=raw.source_url,
            source_platform="Zwayam",
            source_url=raw.source_url,
        )
