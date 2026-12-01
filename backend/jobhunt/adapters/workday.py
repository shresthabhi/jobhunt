"""Workday CXS API.

List:   POST https://{host}/wday/cxs/{tenant}/{site}/jobs  {"appliedFacets", "limit"<=20, "offset"}
Detail: GET  https://{host}/wday/cxs/{tenant}/{site}{externalPath}  -> jobPostingInfo

Country filter (config.yaml scrape.countries): a country facet if the board has one, otherwise
the location facet values that name the country (or, for India, a known Indian city). Some boards
reject a filter with HTTP 422; then the next variant is tried, and finally no filter, keeping only
postings whose listing location names a wanted country/city (as the old career_job_monitor did).

No cap on postings or detail requests. Workday tenants share one Cloudflare front end that
answers bursts with 429: a 429 while paging or fetching details keeps what was collected (marked
partial, so nothing is closed), and postings without a fetched detail are stored from the listing
alone (storage keeps any description already saved).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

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
from jobhunt.util import utcnow

PAGE = 20
# Detail requests (one per job) are the expensive part. After a company's first successful
# run, details are fetched only for jobs we don't hold a description for AND that were posted
# within this window: 7 days if the last successful run was within 7 days, else 30.
RECENT_DAYS = 7
CATCH_UP_DAYS = 30
_POSTED_AGO = re.compile(r"(\d+)\+?\s*days?\s+ago", re.I)
_REQ_ID = re.compile(r"_([A-Za-z0-9_-]+?)(?:-\d)?$")


def _location_rx(countries: list[str]) -> re.Pattern | None:
    if not countries:
        return None
    words = [c.lower() for c in countries]
    if "india" in [c.lower() for c in countries]:
        words += [c.lower() for c in INDIAN_CITIES]
    return re.compile(r"\b(" + "|".join(map(re.escape, words)) + r")\b", re.I)


def _listing_matches(p: dict, rx: re.Pattern | None) -> bool:
    """Keep a posting when the listing names a wanted place, or does not say ('3 Locations')."""
    if rx is None:
        return True
    text = f"{p.get('locationsText') or ''} {p.get('externalPath') or ''}".replace("-", " ")
    if rx.search(text):
        return True
    return bool(re.match(r"\s*\d+\s+locations?\b", p.get("locationsText") or "", re.I))


def _req_id(p: dict) -> str | None:
    """The requisition id from the listing (what jobPostingInfo.jobReqId holds).

    Usually bulletFields[0], and the URL ends in "_<id>" or "_<id>-<n>"; when bulletFields
    doesn't match the URL tail, the tail after the last "_" is used (minus a "-<n>" suffix
    only if that suffix is not part of the id itself)."""
    path = p.get("externalPath") or ""
    tail = path.rsplit("/", 1)[-1]
    for bf in p.get("bulletFields") or []:
        if bf and re.search(rf"_{re.escape(bf)}(?:-\d+)?$", tail):
            return bf
    if m := _REQ_ID.search(tail):
        return m.group(1)
    return (p.get("bulletFields") or [None])[0] or path or None


def _posted_age_days(p: dict) -> int | None:
    """Age from the listing's postedOn ("Posted Today", "Posted 3 Days Ago", "Posted 30+ Days
    Ago"); "30+" counts as 31 so it falls outside a 30-day window. None if not parseable."""
    text = (p.get("postedOn") or "").lower()
    if "today" in text:
        return 0
    if "yesterday" in text:
        return 1
    if m := _POSTED_AGO.search(text):
        return int(m.group(1)) + (1 if "+" in text else 0)
    return None


def detail_window(last_success_at: datetime | None, now: datetime) -> int | None:
    """Days of postings to fetch details for; None = everything (no successful run yet)."""
    if last_success_at is None:
        return None
    return RECENT_DAYS if now - last_success_at <= timedelta(days=RECENT_DAYS) else CATCH_UP_DAYS


def _facet_candidates(facets: list[dict], countries: list[str]) -> list[tuple[dict, str]]:
    """Filters to try, best first: [(appliedFacets, note), ...]."""
    out = []
    while True:
        applied, note = _facet_filter(facets, countries, skip=[a for a, _ in out])
        if not applied:
            return out
        out.append((applied, note))


def _facet_filter(
    facets: list[dict], countries: list[str], skip: list[dict] | None = None
) -> tuple[dict, str]:
    """Return (appliedFacets, note); variants listed in `skip` are not returned again."""
    skip = skip or []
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
        if out not in skip:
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
        if out not in skip:
            return out, f"{n} location facet values matching {countries}"
        # one location facet parameter at a time (boards reject some parameters)
        for param in out:
            single = {param: out[param]}
            if single not in skip:
                return single, f"{len(out[param])} {param} facet values matching {countries}"
    return {}, f"no usable facet for {countries}"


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
        self.partial = False
        notes: list[str] = []

        async def page(offset: int, facets: dict):
            body = {"appliedFacets": facets, "limit": PAGE, "offset": offset, "searchText": ""}
            return await client.post(f"{base}/jobs", json_body=body)

        r = await page(0, {})
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from POST {base}/jobs")
        first = r.json()
        applied: dict = {}
        for cand, note in _facet_candidates(first.get("facets") or [], countries):
            rf = await page(0, cand)
            if rf.status_code == 200:
                applied, first = cand, rf.json()
                notes.append(note)
                break
            if rf.status_code == 429:
                raise AdapterError(f"HTTP 429 from POST {base}/jobs")
            notes.append(f"filter rejected (HTTP {rf.status_code}): {note}")
        local_rx = None if applied else _location_rx(countries)
        if not applied:
            notes.append("no filter; matched listing locations locally" if countries else
                         "no country filter configured")  # fmt: skip

        total = first.get("total") or 0
        postings = list(first.get("jobPostings") or [])
        offset = PAGE
        while offset < total:
            rn = await page(offset, applied)
            if rn.status_code != 200:
                notes.append(f"stopped paging at {offset}/{total}: HTTP {rn.status_code}")
                self.partial = True
                break
            batch = rn.json().get("jobPostings") or []
            if not batch:
                break
            postings += batch
            offset += PAGE
        if len(postings) < total:
            self.partial = True
        listed = len(postings)
        postings = [p for p in postings if _listing_matches(p, local_rx)]

        window = detail_window(company.last_success_at, utcnow())
        notes.append("first run: details for all jobs" if window is None else
                     f"details only for new jobs posted in the last {window} days")  # fmt: skip
        out = []
        detail_stop: str | None = None
        skipped_known = skipped_old = 0
        for p in postings:
            path = p.get("externalPath")
            detail = None
            if _req_id(p) in company.known_ids:
                skipped_known += 1
                path = None
            elif window is not None and (age := _posted_age_days(p)) is not None and age > window:
                skipped_old += 1
                path = None
            if path and detail_stop is None:
                d = await client.get(f"{base}{path}", detail=True)
                if d.status_code == 200:
                    detail = d.json()
                elif d.status_code == 429:
                    detail_stop = "HTTP 429"
            info = (detail or {}).get("jobPostingInfo") or {}
            jid = info.get("jobReqId") or _req_id(p)
            url_path = p.get("externalPath")
            out.append(
                RawJob(
                    source_id=jid,
                    source_url=info.get("externalUrl")
                    or (f"https://{host}/{site}{url_path}" if url_path else None),
                    listing=p,
                    detail=detail,
                    listing_only=detail is None,
                )
            )
        without = sum(1 for x in out if x.detail is None) - skipped_known - skipped_old
        notes.append(f"{total} jobs listed, {listed} fetched, {len(out)} kept")
        if skipped_known or skipped_old:
            notes.append(f"details skipped: {skipped_known} already stored, "
                         f"{skipped_old} older than {window} days")  # fmt: skip
        if without > 0:
            notes.append(f"{without} without details ({detail_stop or 'detail request failed'})")
        self.last_note = "; ".join(notes)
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
