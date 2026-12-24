"""Eightfold AI career sites (PCSX API).

board_token = "{host}|{domain}", e.g. "jobs.amdocs.com|amdocs.com". A third part,
"{host}|{domain}|requisition", stores the employer's requisition number (displayJobId) as the job
id instead of Eightfold's position id. Use it for a company moved here from another ATS that
stored the same numbers, so its jobs carry over instead of closing and reappearing as new.

List:   GET https://{host}/api/pcsx/search?domain={domain}&query=&location={country}
            &start={N}&sort_by=timestamp          -> data.positions (10 per page), data.count
Detail: GET https://{host}/api/pcsx/position_details?position_id={id}&domain={domain}&hl=en
            -> data.jobDescription (HTML), publicUrl, efcustom* fields

robots.txt on Eightfold hosts disallows "/" but explicitly allows /api/pcsx and /careers.
The older /api/apply/v2 API answers 403 ("Not authorized for PCSX") on PCSX tenants.

Country filter (config.yaml scrape.countries): passed as the `location` query, one search per
country (without it the server geolocates our IP and defaults to a US city). Results are checked
client-side: positions with no location in the requested country are dropped and counted in
last_note.

postedTs is epoch *seconds* (verified: Microsoft job page "Date posted Oct 29, 2026" ==
postedTs 1793257651; Amdocs JSON-LD datePosted 2026-11-23T07:30:48 == postedTs 1795419048).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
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
    parse_location,
)
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed
from jobhunt.settings import load_user_config

MAX_PAGES = 500  # safety stop (10 positions per page)

# ISO-3166 alpha-2 codes used in standardizedLocations ("Pune, MH, IN") for configured countries.
_ISO2 = {"india": "IN", "united states": "US", "united kingdom": "GB", "singapore": "SG",
         "germany": "DE", "canada": "CA", "australia": "AU", "united arab emirates": "AE",
         "netherlands": "NL", "france": "FR", "ireland": "IE", "japan": "JP", "poland": "PL",
         "spain": "ES", "mexico": "MX", "brazil": "BR", "israel": "IL"}  # fmt: skip


def _in_country(p: dict, country: str) -> bool:
    code = _ISO2.get(country.lower())
    for s in p.get("standardizedLocations") or []:
        parts = [x.strip() for x in str(s).split(",")]
        if code and parts and parts[-1].upper() == code:
            return True
    rx = re.compile(rf"\b{re.escape(country)}\b", re.I)
    return any(rx.search(str(s)) for s in p.get("locations") or [])


def _epoch_s(v) -> tuple[str | None, object]:
    if v in (None, ""):
        return None, None
    try:
        return str(v), datetime.fromtimestamp(int(v), UTC).date()
    except (TypeError, ValueError, OverflowError, OSError):
        return str(v), None


def _work_site(text: str | None) -> str | None:
    """Microsoft-style 'Work site' text: '3 days / week in-office', 'Fully on-site',
    '0 days / week in-office – remote'. Their workLocationOption is 'onsite' for all of these,
    so the explicit text wins when present."""
    if not text:
        return None
    t = text.lower()
    if "remote" in t:
        return "remote"
    m = re.match(r"\s*(\d)\s*days?\s*/\s*week", t)
    if m:
        n = int(m[1])
        return "remote" if n == 0 else "hybrid" if n < 5 else "onsite"
    if re.search(r"\bfully on-?site\b", t):
        return "onsite"
    return None


def _first(v) -> str | None:
    if isinstance(v, list):
        return clean(v[0]) if v else None
    return clean(v)


def _job_ids(positions: dict[str, dict], company: CompanyRef) -> dict[str, str]:
    """Position id -> stored job id: the position id itself, or with a "|requisition" token the
    requisition number. That number can repeat; only its lowest position id then gets it."""
    if (company.board_token or "").split("|")[2:] != ["requisition"]:
        return {pid: pid for pid in positions}
    out: dict[str, str] = {}
    used: set[str] = set()
    for pid in sorted(positions, key=lambda x: (len(x), x)):
        req = clean(positions[pid].get("displayJobId"))
        out[pid] = req if req and req not in used else pid
        used.add(out[pid])
    return out


class EightfoldAdapter:
    name = "eightfold"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return (
            company.platform == "Eightfold"
            and bool(company.board_token)
            and "|" in (company.board_token or "")
        )

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        host, domain, *_ = company.board_token.split("|")
        base = f"https://{host}"
        countries = (load_user_config().get("scrape") or {}).get("countries") or []

        async def search(location: str, start: int) -> dict:
            url = (
                f"{base}/api/pcsx/search?domain={quote(domain)}&query="
                f"&location={quote(location)}&start={start}&sort_by=timestamp"
            )
            try:
                r = await client.get(url)
            except RobotsDisallowed as e:
                raise AdapterError(str(e)) from e
            if r.status_code != 200 or not r.is_json:
                raise AdapterError(f"HTTP {r.status_code} from {url}")
            d = r.json()
            if d.get("status") not in (None, 200) or not isinstance(d.get("data"), dict):
                raise AdapterError(f"unexpected PCSX response from {url}: {r.text[:200]}")
            return d["data"]

        positions: dict[str, dict] = {}
        notes = []
        for loc in countries or [""]:
            start, total, dropped = 0, None, 0
            for _ in range(MAX_PAGES):
                data = await search(loc, start)
                batch = data.get("positions") or []
                total = data.get("count") or 0
                if not batch:
                    break
                for p in batch:
                    if loc and not _in_country(p, loc):
                        dropped += 1
                        continue
                    positions.setdefault(str(p["id"]), p)
                start += len(batch)
                if start >= total:
                    break
            label = f"location={loc!r}" if loc else "no country filter configured"
            notes.append(
                f"{label}: {total} listed"
                + (f", {dropped} dropped (no {loc} location)" if dropped else "")
            )
        self.last_note = "; ".join(notes) + f"; {len(positions)} unique positions"

        out = []
        job_ids = _job_ids(positions, company)
        for pid, p in positions.items():
            jid = job_ids[pid]
            if jid in company.known_ids:  # description already stored: no detail request
                url = f"{base}{p['positionUrl']}" if p.get("positionUrl") else None
                out.append(known_job(jid, url, p))
                continue
            detail = None
            url = f"{base}/api/pcsx/position_details?position_id={pid}&domain={quote(domain)}&hl=en"
            try:
                r = await client.get(url, detail=True)
                if r.status_code == 200 and r.is_json:
                    detail = (r.json() or {}).get("data") or None
            except RobotsDisallowed:
                detail = None
            public = (detail or {}).get("publicUrl") or (
                f"{base}{p['positionUrl']}" if p.get("positionUrl") else None
            )
            out.append(RawJob(source_id=jid, source_url=public, listing=p, detail=detail))
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        d = raw.detail or {}
        get = lambda k: d.get(k) if d.get(k) not in (None, "", []) else p.get(k)  # noqa: E731
        countries = (load_user_config().get("scrape") or {}).get("countries") or []

        locs = [clean(x) for x in get("locations") or [] if clean(x)]
        std = [clean(x) for x in get("standardizedLocations") or [] if clean(x)]
        # city/state/country from one standardized location: prefer one in a configured
        # country, and an ASCII one (Eightfold sometimes lists a native-script duplicate first).
        codes = {_ISO2.get(c.lower()) for c in countries} - {None}
        in_c = [s for s in std if s.split(",")[-1].strip().upper() in codes] or std
        pick = next((s for s in in_c if s.isascii()), in_c[0] if in_c else None)
        workplace = _work_site(_first(d.get("efcustomTextWorkSite"))) or normalize_workplace(
            get("workLocationOption")
        )
        loc = parse_location(pick, workplace)
        if loc.country is None and pick:
            last = pick.split(",")[-1].strip().lower()
            loc.country = COUNTRIES.get(last)
        posted_raw, posted = _epoch_s(get("postedTs"))
        html = d.get("jobDescription")
        title = clean(get("name"))
        return Job(
            job_id=str(raw.source_id),  # see _job_ids
            company_name=company.name,
            role_title=title,
            department=clean(get("department")),
            posted_date=posted,
            posted_date_raw=posted_raw,
            location_raw="; ".join(dict.fromkeys(locs)) or pick,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(_first(d.get("efcustomTextEmploymentType"))),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=clean(
                ((d.get("positionUserActions") or {}).get("applyAction") or {}).get("applyUrl")
            )
            or raw.source_url,
            source_platform="Eightfold",
            source_url=raw.source_url,
        )
