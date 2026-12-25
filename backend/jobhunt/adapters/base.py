"""Adapter interface, the normalised Job schema, and shared field parsers.

Rule for every parser: return None unless the value is literally present and unambiguous.
Nothing is estimated (no salary guesses, no inferred dates).
"""

from __future__ import annotations

import hashlib
import html as htmllib
import re
from datetime import UTC, date, datetime
from typing import Any, Protocol

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from jobhunt.crawl.polite import PoliteClient


class CompanyRef(BaseModel):
    """What an adapter needs to know about a company (decoupled from the ORM)."""

    name: str
    slug: str
    platform: str | None = None
    board_token: str | None = None
    api_endpoint: str | None = None
    careers_url: str | None = None
    default_country: str | None = None  # for jobs that name none (turbohire); set in overrides
    # incremental-scrape hints (filled by scrape.run_company before every company)
    last_success_at: datetime | None = None  # end of this company's last OK run, UTC
    known_ids: frozenset[str] = frozenset()  # job ids already stored with a description
    # source_url -> job_id for the same jobs: for adapters whose job id is only known after
    # the detail page is read (generic_browser), the URL is what identifies a known job
    known_urls: dict[str, str] = Field(default_factory=dict)


class RawJob(BaseModel):
    """Unmodified source data for one posting (list item + optional detail payload)."""

    source_id: str | None
    source_url: str | None
    listing: dict[str, Any]
    detail: dict[str, Any] | None = None
    page_html: str | None = None  # for HTML-scraped postings
    attachments: list[str] = Field(default_factory=list)  # URLs of linked JD files
    # True when only the list entry was read (no detail): storage then leaves an existing
    # row's detail fields intact
    listing_only: bool = False
    listing_posted_date: date | None = None  # date derived from the listing at fetch time


class Job(BaseModel):
    job_id: str
    company_name: str
    role_title: str | None = None
    department: str | None = None
    team: str | None = None
    posted_date: date | None = None
    posted_date_raw: str | None = None
    # set by sources whose only date moves when the posting is edited (Accenture): storage then
    # keeps the earliest posted_date while the job stays open and records the edit
    source_updated_date: date | None = None
    closing_date: date | None = None
    closing_date_raw: str | None = None
    location_raw: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    workplace_type: str | None = None  # remote / hybrid / onsite
    employment_type: str | None = None
    experience_raw: str | None = None
    experience_min_years: float | None = None
    experience_max_years: float | None = None
    salary_raw: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_period: str | None = None
    description_text: str | None = None
    description_html: str | None = None
    apply_url: str | None = None
    source_platform: str
    source_url: str | None = None
    attachments: list[str] = Field(default_factory=list)


class AdapterError(Exception):
    """Raised with a human-readable reason when a company can't be fetched."""


class JobAdapter(Protocol):
    name: str  # matches companies.adapter_tag

    def can_handle(self, company: CompanyRef) -> bool: ...

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]: ...

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job: ...


# --------------------------------------------------------------------------- helpers


def known_job(
    job_id: str,
    source_url: str | None,
    listing: dict[str, Any] | None = None,
    **extra: Any,
) -> RawJob:
    """A job whose detail request is skipped because its description is already stored.

    Two rules keep a skip from looking like a change (see docs/cache-and-storage.md):
    the job is still returned (a job missing from the result is closed), and `normalize()`
    must produce the same `job_id` as when it was stored. `listing_only=True` tells storage to
    keep every stored detail field and only mark the job as seen again. `listing` may be empty:
    each adapter's normalize() must cope with a job that has no detail data."""
    return RawJob(
        source_id=job_id, source_url=source_url, listing=listing or {}, listing_only=True, **extra
    )


def fallback_job_id(company_name: str, url: str | None) -> str:
    return "h" + hashlib.sha1(f"{company_name}|{url or ''}".encode()).hexdigest()[:16]


def clean(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def plain(v: str | None) -> str | None:
    """Unescape HTML entities in a plain-text field ('&#8211;' in titles). Never use on HTML."""
    return clean(htmllib.unescape(v)) if v and "&" in v else v


def html_to_text(fragment: str | None) -> str | None:
    if not fragment:
        return None
    if "&lt;" in fragment and "<" not in fragment:  # Greenhouse double-escapes content
        fragment = htmllib.unescape(fragment)
    tree = HTMLParser(fragment)
    for tag in tree.css("script, style"):
        tag.decompose()
    for br in tree.css("br"):
        br.replace_with("\n")
    blocks = []
    root = tree.body or tree.root
    if root is None:
        return None
    text = root.text(separator="\n")
    for line in text.splitlines():
        line = re.sub(r"[ \t ]+", " ", line).strip()
        if line or (blocks and blocks[-1]):
            blocks.append(line)
    out = "\n".join(blocks).strip()
    return out or None


def unescape_html(fragment: str | None) -> str | None:
    if not fragment:
        return None
    return htmllib.unescape(fragment) if "&lt;" in fragment and "<" not in fragment else fragment


def parse_date(value: Any, *, epoch_ms: bool = False) -> date | None:
    """ISO-8601 date/datetime strings, or epoch milliseconds when the source documents them."""
    if value is None or value == "":
        return None
    if epoch_ms:
        try:
            return datetime.fromtimestamp(int(value) / 1000, UTC).date()
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    s = str(value).strip()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s[:10])
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    return None


_DMY_MONTH = re.compile(
    r"^(\d{1,2})(?:st|nd|rd|th)?[\s-]+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,-]+(\d{4})$",
    re.I,
)
_MDY_MONTH = re.compile(
    r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})$",
    re.I,
)
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
    )
}


def parse_human_date(value: str | None) -> date | None:
    """'05 Nov 2026', 'Nov 5, 2026', ISO. Purely numeric d/m vs m/d forms are ambiguous -> None."""
    if not value:
        return None
    s = value.strip()
    if d := parse_date(s):
        return d
    for rx, order in ((_DMY_MONTH, "dmy"), (_MDY_MONTH, "mdy")):
        m = rx.match(s)
        if m:
            if order == "dmy":
                day, mon, year = int(m[1]), _MONTHS[m[2][:3].lower()], int(m[3])
            else:
                mon, day, year = _MONTHS[m[1][:3].lower()], int(m[2]), int(m[3])
            try:
                return date(year, mon, day)
            except ValueError:
                return None
    return None


# ---- location

INDIAN_STATES = {
    "andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh", "goa", "gujarat",
    "haryana", "himachal pradesh", "jharkhand", "karnataka", "kerala", "madhya pradesh",
    "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland", "odisha", "punjab", "rajasthan",
    "sikkim", "tamil nadu", "telangana", "tripura", "uttar pradesh", "uttarakhand", "west bengal",
    "delhi", "new delhi", "jammu and kashmir", "chandigarh", "puducherry", "ladakh",
}  # fmt: skip
STATE_ABBR = {"ka": "Karnataka", "mh": "Maharashtra", "tn": "Tamil Nadu", "ts": "Telangana",
              "tg": "Telangana", "dl": "Delhi", "hr": "Haryana", "up": "Uttar Pradesh",
              "gj": "Gujarat", "wb": "West Bengal", "kl": "Kerala",
              "ap": "Andhra Pradesh", "ut": "Uttarakhand",
              "rj": "Rajasthan"}  # fmt: skip
COUNTRIES = {
    "india": "India", "in": "India", "ind": "India", "united states": "United States",
    "usa": "United States", "us": "United States", "united kingdom": "United Kingdom",
    "uk": "United Kingdom", "singapore": "Singapore", "germany": "Germany", "canada": "Canada",
    "australia": "Australia", "united arab emirates": "United Arab Emirates",
    "uae": "United Arab Emirates",
    "netherlands": "Netherlands", "france": "France", "ireland": "Ireland", "japan": "Japan",
    "philippines": "Philippines", "indonesia": "Indonesia", "malaysia": "Malaysia",
    "poland": "Poland", "spain": "Spain", "mexico": "Mexico", "brazil": "Brazil",
    "china": "China", "israel": "Israel", "vietnam": "Vietnam", "saudi arabia": "Saudi Arabia",
}  # fmt: skip
INDIAN_CITIES = {
    "bengaluru", "bangalore", "mumbai", "navi mumbai", "pune", "hyderabad", "chennai", "gurugram",
    "gurgaon", "noida", "greater noida", "new delhi", "delhi", "kolkata", "ahmedabad", "jaipur",
    "kochi", "cochin", "thiruvananthapuram", "trivandrum", "coimbatore", "indore", "chandigarh",
    "mohali", "nagpur", "vadodara", "surat", "lucknow", "bhubaneswar", "visakhapatnam", "mysuru",
    "mysore", "mangaluru", "mangalore", "thane", "goa", "bhopal", "patna", "ranchi", "guwahati",
    "gandhinagar", "manesar", "pollachi",
}  # fmt: skip


class Location(BaseModel):
    raw: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    workplace_type: str | None = None


def workplace_from_text(*texts: str | None) -> str | None:
    hay = " ".join(t for t in texts if t).lower()
    if not hay:
        return None
    if re.search(r"\bhybrid\b", hay):
        return "hybrid"
    if re.search(r"\b(remote|work from home|wfh|anywhere)\b", hay):
        return "remote"
    if re.search(r"\b(on-?site|in-?office|work from office|wfo)\b", hay):
        return "onsite"
    return None


def normalize_workplace(value: str | None) -> str | None:
    if not value:
        return None
    v = value.lower().replace("_", "").replace("-", "").replace(" ", "")
    if v in ("remote", "fullyremote", "telecommute"):
        return "remote"
    if v == "hybrid":
        return "hybrid"
    if v in ("onsite", "inoffice", "office", "onpremise"):
        return "onsite"
    return None


def parse_location(raw: str | None, workplace: str | None = None) -> Location:
    """Split 'City, State, Country'. Only fills parts we can identify; others stay None."""
    loc = Location(raw=clean(raw), workplace_type=workplace or workplace_from_text(raw))
    if not loc.raw:
        return loc
    # multi-location: "A; B", "A | B", "A / B", "A or B", "A +2 more", "Delhi&Mumbai"
    first = re.split(r"\s*(?:;|\||/| or |\+\s*\d+ more|(?<=[a-z])&(?=[A-Z]))\s*", loc.raw)[0]
    first = re.sub(r"\s*\((?:remote|hybrid|on-?site|wfh)\)\s*$", "", first, flags=re.I)
    parts = [p.strip() for p in re.split(r"\s*,\s*|\s+-\s+", first) if p.strip()]
    for i, p in enumerate(parts):
        # "India Remote", "Remote India", "Bengaluru Hybrid": the place without the workplace word
        p = re.sub(r"^(?:remote|hybrid|on-?site|wfh)\s+|\s+(?:remote|hybrid|on-?site|wfh)$", "", p,
                   flags=re.I) or p  # fmt: skip
        low = p.lower()
        if i == 0 and low in INDIAN_CITIES and loc.city is None:  # "New Delhi", "Goa": city first
            loc.city = p.title() if p.islower() or p.isupper() else p
            loc.country = loc.country or "India"
        elif low in COUNTRIES and loc.country is None:
            loc.country = COUNTRIES[low]
        elif loc.country is None and re.fullmatch(r"(pan|all)[- ]?india", low):
            loc.country = "India"
        elif low in INDIAN_STATES and loc.state is None:
            loc.state = p.title() if p.islower() or p.isupper() else p
            loc.country = loc.country or "India"
        elif low in STATE_ABBR and loc.state is None and len(parts) > 1:
            loc.state = STATE_ABBR[low]
            loc.country = loc.country or "India"
        elif low in INDIAN_CITIES and loc.city is None:
            loc.city = p.title() if p.islower() or p.isupper() else p
            loc.country = loc.country or "India"
    if loc.city is None and parts:
        cand = parts[0]
        low = cand.lower()
        if (
            low not in COUNTRIES
            and low not in INDIAN_STATES
            and not re.search(r"remote|hybrid|multiple|various|anywhere|location|\d", low)
            # regions are not cities ("North East, India", "South Zone", "Pan India")
            and not re.fullmatch(
                r"(north|south|east|west|central|north ?east|north ?west|south ?east|south ?west)"
                r"( (india|zone|region|coast))?|.*\b(region|zone|circle|cluster)|(pan|all)[- ]?india",
                low,
            )
            and len(parts) >= 2
        ):
            loc.city = cand
    return loc


# ---- employment type, experience, salary


_NOT_EMPLOYMENT_TYPES = {
    "all", "any", "other", "others", "n/a", "na", "none", "select",
    "remote", "onsite", "on site", "hybrid", "offshore", "onsite offshore", "wfh", "office",
    "walk in", "walkin",  # a hiring event, not a type of employment
}  # fmt: skip


def normalize_employment_type(value: str | None) -> str | None:
    if not value:
        return None
    v = value.lower().replace("_", " ").replace("-", " ")
    # filter placeholders and workplace words that some boards put in the type field
    if v.strip() in _NOT_EMPLOYMENT_TYPES:
        return None
    if "intern" in v:
        return "Internship"
    if "contract" in v or "consult" in v or "freelance" in v:
        return "Contract"
    if "part" in v:
        return "Part-time"
    if "temp" in v:
        return "Temporary"
    if "full" in v or v.strip() in ("permanent", "regular", "employee"):
        return "Full-time"
    return value.strip()


_EXP_RANGE = re.compile(
    r"(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:-|–|—|to)\s*(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)\b", re.I
)
_EXP_MIN = re.compile(
    r"(?:minimum\s+(?:of\s+)?|at\s+least\s+)?(\d{1,2}(?:\.\d)?)\s*\+\s*(?:years?|yrs?)\b"
    r"|(?:minimum\s+(?:of\s+)?|at\s+least\s+)(\d{1,2}(?:\.\d)?)\s*(?:years?|yrs?)\b",
    re.I,
)
_EXP_CONTEXT = re.compile(r"experience|exp\b|yrs", re.I)


def parse_experience(*texts: str | None, structured: tuple[Any, Any] | None = None):
    """(raw, min, max). Structured min/max win; else a range/minimum stated near 'experience'.

    Only the title and short structured strings are searched loosely; descriptions must say
    'N years ... experience' within one sentence fragment."""
    if structured and any(x not in (None, "") for x in structured):
        lo, hi = structured
        try:
            lo_f = float(lo) if lo not in (None, "") else None
            hi_f = float(hi) if hi not in (None, "") else None
        except (TypeError, ValueError):
            lo_f = hi_f = None
        raw = f"{lo if lo not in (None, '') else '?'}-{hi if hi not in (None, '') else '?'} years"
        return raw, lo_f, hi_f
    for t in texts:
        if not t:
            continue
        for frag in re.split(r"[.\n;•]", t):
            if len(frag) > 300 or not _EXP_CONTEXT.search(frag):
                continue
            if m := _EXP_RANGE.search(frag):
                lo, hi = float(m[1]), float(m[2])
                if lo <= hi <= 40:
                    return m[0].strip(), lo, hi
            if m := _EXP_MIN.search(frag):
                lo = float(m[1] or m[2])
                if lo <= 40:
                    return m[0].strip(), lo, None
    return None, None, None


class Salary(BaseModel):
    raw: str | None = None
    min: float | None = None
    max: float | None = None
    currency: str | None = None
    period: str | None = None


_CUR = {"₹": "INR", "inr": "INR", "rs": "INR", "rs.": "INR", "$": "USD", "usd": "USD",
        "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP"}  # fmt: skip


def parse_salary_text(raw: str | None) -> Salary:
    """Parse an explicit salary string. Needs a currency marker or 'LPA'; otherwise raw only."""
    sal = Salary(raw=clean(raw))
    if not sal.raw:
        return sal
    s = sal.raw.replace(",", "")
    lpa = re.search(r"\b(lpa|lakhs?\s*(?:per\s*annum|p\.?a\.?)?|lacs?)\b", s, re.I)
    cur = re.search(r"(₹|\$|€|£|\b(?:INR|USD|EUR|GBP|Rs\.?))", s, re.I)
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", s)]
    if not nums or not (lpa or cur):
        return sal
    mult = 1.0
    if lpa:
        mult = 100_000.0
        sal.currency = "INR"
        sal.period = "year"
    elif re.search(r"\d\s*k\b", s, re.I):
        mult = 1000.0
    if cur:
        sal.currency = _CUR.get(cur[1].lower(), sal.currency)
    if re.search(r"per\s*(year|annum)|/\s*(yr|year)|annual|\bp\.?a\.?\b", s, re.I):
        sal.period = "year"
    elif re.search(r"per\s*month|/\s*(mo|month)|monthly", s, re.I):
        sal.period = "month"
    elif re.search(r"per\s*hour|/\s*(hr|hour)|hourly", s, re.I):
        sal.period = "hour"
    vals = [n * mult for n in nums[:2]]
    sal.min = vals[0]
    sal.max = vals[1] if len(vals) > 1 else None
    return sal


def finalize_job(job: Job) -> Job:
    """Shared post-processing applied to every adapter's output."""
    job.role_title = plain(job.role_title)
    job.department = plain(job.department)
    job.team = plain(job.team)
    job.location_raw = plain(job.location_raw)
    if job.experience_raw is None and job.experience_min_years is None:
        raw, lo, hi = parse_experience(job.role_title, job.description_text)
        job.experience_raw, job.experience_min_years, job.experience_max_years = raw, lo, hi
    if job.description_text is None and job.description_html:
        job.description_text = html_to_text(job.description_html)
    if job.workplace_type is None:
        job.workplace_type = workplace_from_text(job.location_raw, job.role_title)
    return job
