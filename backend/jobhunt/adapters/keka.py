"""Keka Hire career portals ({token}.keka.com/careers).

List:     GET https://{token}.keka.com/careers/api/jobs/default/active
          -> every active job with full description HTML (no pagination, no server filters).
Settings: GET https://{token}.keka.com/careers/api/organization/default/careerportalinfo
          -> jobListingSetting.jobFields = the fields the company chose to show on its portal.
Job page: https://{token}.keka.com/careers/jobdetails/{id}

robots.txt on *.keka.com is `Disallow: /` + `Allow: /careers`; both endpoints live under /careers.
Enums come from the portal's own script (cdn.keka.com/careers/.../app.min.js):
jobType 1 = Part Time, 2 = Full Time; salaryPeriod 0 = Not Available, 1 = Hourly,
2 = Bi Weekly, 3 = Monthly, 4 = Annual.

Salary: the API returns salaryRange for every job (often 0 - 0 placeholders), but the portal only
displays it when the company enabled the "salaryRange" job field. We only keep it in that case
and only for non-zero amounts.
"""

from __future__ import annotations

import re

from jobhunt.adapters.base import (
    COUNTRIES,
    INDIAN_CITIES,
    STATE_ABBR,
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    parse_date,
    parse_location,
)  # fmt: skip
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed

JOB_TYPES = {1: "Part-time", 2: "Full-time"}
SALARY_PERIODS = {1: "hour", 3: "month", 4: "year"}  # 2 = bi-weekly has no Job equivalent

_EXP_RANGE = re.compile(
    r"^\s*(\d{1,2}(?:\.\d+)?)\s*(?:-|–|to)\s*(\d{1,2}(?:\.\d+)?)\s*(?:\+\s*)?(?:years?|yrs?)?\s*$",
    re.I,
)
_EXP_PLUS = re.compile(r"^\s*(\d{1,2}(?:\.\d+)?)\s*\+\s*(?:years?|yrs?)?\s*$", re.I)


def _experience(raw: str | None) -> tuple[str | None, float | None, float | None]:
    """Keka's experience is a free-text field. Only explicit ranges ('1-3', '2 - 5 Years') and
    minimums ('8+') become numbers; a bare '5' stays raw-only (min vs exact is ambiguous)."""
    raw = clean(raw)
    if not raw or not re.search(r"\d", raw):  # '', 'N/A', 'Fresher'... -> let finalize_job look
        return None, None, None
    if m := _EXP_RANGE.match(raw):
        lo, hi = float(m[1]), float(m[2])
        if lo <= hi <= 40:
            return raw, lo, hi
    if m := _EXP_PLUS.match(raw):
        return raw, float(m[1]), None
    return raw, None, None


def _published(value) -> tuple[str | None, object]:
    """publishedOn; Keka uses .NET's DateTime.MinValue ('0001-01-01T00:00:00') for 'unset'."""
    raw = clean(value)
    d = parse_date(raw)
    if d is None or d.year < 2000:
        return None, None
    return raw, d


def _city(loc: dict) -> str | None:
    city = clean(loc.get("city"))
    if not city or city.upper() == "NA" or city.lower() in COUNTRIES:
        return None
    if "," in city:  # e.g. "Delhi, India" typed into the city field
        city = city.split(",")[0].strip()
    return city.title() if city.isupper() or city.islower() else city


def _state(loc: dict) -> str | None:
    st = clean(loc.get("state"))
    if not st:
        return None
    if len(st) <= 3:
        return STATE_ABBR.get(st.lower())  # unknown abbreviations stay None
    return st


def _country(loc: dict) -> str | None:
    name = clean(loc.get("countryName"))
    if name:
        return name
    code = clean(loc.get("countryCode"))
    return COUNTRIES.get(code.lower()) if code else None


class KekaAdapter:
    name = "keka"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Keka" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        base = f"https://{company.board_token}.keka.com/careers"
        url = f"{base}/api/jobs/default/active"
        try:
            r = await client.get(url)
        except RobotsDisallowed as e:
            raise AdapterError(str(e)) from e
        if "TenantNotFound" in r.url:
            raise AdapterError(f"Keka tenant '{company.board_token}' does not exist ({r.url})")
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        try:
            jobs = r.json()
        except ValueError as e:
            raise AdapterError(f"non-JSON response from {url}") from e
        if not isinstance(jobs, list):
            raise AdapterError(f"unexpected payload from {url}: {type(jobs).__name__}")

        fields: list[str] = []
        try:
            info = await client.get(f"{base}/api/organization/default/careerportalinfo")
            if info.status_code == 200:
                setting = (info.json() or {}).get("jobListingSetting") or {}
                fields = [str(f).lower() for f in setting.get("jobFields") or []]
        except (RobotsDisallowed, ValueError):
            pass
        show_salary = "salaryrange" in fields
        self.last_note = (
            f"{len(jobs)} active jobs (no server-side location filter); "
            f"salary {'shown' if show_salary else 'hidden'} on portal"
        )
        return [
            RawJob(
                source_id=str(j["id"]),
                source_url=f"{base}/jobdetails/{j['id']}",
                listing=j,
                detail={"show_salary": show_salary},
            )
            for j in jobs
            if j.get("id") is not None
        ]

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        j = raw.listing
        locs = [x for x in j.get("jobLocations") or [] if isinstance(x, dict)]
        names = [clean(x.get("name")) or _city(x) for x in locs]
        loc_raw = "; ".join(n for n in names if n) or None
        parsed = parse_location(loc_raw)
        first = locs[0] if locs else {}
        # prefer a well-known city named in the label (the free-text city field has typos)
        known = parsed.city if parsed.city and parsed.city.lower() in INDIAN_CITIES else None
        city = known or _city(first) or parsed.city
        state = _state(first) or parsed.state
        country = _country(first) or parsed.country

        posted_raw, posted = _published(j.get("publishedOn"))
        exp_raw, exp_lo, exp_hi = _experience(j.get("experience"))

        salary_raw = salary_min = salary_max = currency = period = None
        sr = j.get("salaryRange") or {}
        if (raw.detail or {}).get("show_salary") and (sr.get("minimum") or sr.get("maximum")):
            salary_raw = clean(j.get("salaryRangeFormat"))
            salary_min = sr.get("minimum") or None
            salary_max = sr.get("maximum") or None
            currency = clean(sr.get("currency"))
            period = SALARY_PERIODS.get(sr.get("salaryPeriod"))
            if salary_raw is None:
                salary_raw = f"{currency or ''} {sr.get('minimum')} - {sr.get('maximum')}".strip()

        html = j.get("description")
        return Job(
            job_id=str(j["id"]),
            company_name=company.name,
            role_title=clean(j.get("title")),
            department=clean(j.get("departmentName")),
            posted_date=posted,
            posted_date_raw=posted_raw,
            location_raw=loc_raw,
            city=city,
            state=state,
            country=country,
            workplace_type=parsed.workplace_type,
            employment_type=JOB_TYPES.get(j.get("jobType")),
            experience_raw=exp_raw,
            experience_min_years=exp_lo,
            experience_max_years=exp_hi,
            salary_raw=salary_raw,
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=currency,
            salary_period=period,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="Keka",
            source_url=raw.source_url,
        )
