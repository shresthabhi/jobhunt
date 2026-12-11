"""Zoho Recruit career sites (token = host, e.g. skyroot.zohorecruit.in).

robots.txt on every *.zohorecruit.* host allows only /jobs/*, /careers, /recruit/Portal.na and a
few other public paths, and disallows everything else -- including the JSON API the career page
calls (/recruit/v2/public/Job_Openings). So only the server-rendered HTML is used:

List:   GET https://{host}/jobs/{portal}
        -> <input type="hidden" id="jobs" value="[...]">  (HTML-escaped JSON, all openings)
Detail: GET https://{host}/jobs/{portal}/{id}
        -> var jobs = JSON.parse('[...]')  (JS-escaped JSON, one record with more fields)

Which fields appear is configured per portal. The list often omits Job_Description and
Date_Opened; the detail page is fetched only when the list record has no Job_Description.
Date_Opened is a Zoho date field, always yyyy-mm-dd. No server-side country filter exists.
"""

from __future__ import annotations

import html as htmllib
import json
import re
from urllib.parse import parse_qs, urlsplit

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
    parse_experience,
    parse_location,
    parse_salary_text,
)  # fmt: skip
from jobhunt.crawl.polite import PoliteClient

_LIST_INPUT = re.compile(r'<input[^>]*\bvalue="([^"]*)"[^>]*\bid="jobs"', re.S)
_DETAIL_VAR = re.compile(r"var\s+jobs\s*=\s*JSON\.parse\('((?:[^'\\]|\\.)*)'\)", re.S)
_JS_ESC = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)", re.S)
_JS_SIMPLE = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _js_unescape(s: str) -> str:
    def rep(m: re.Match) -> str:
        e = m.group(1)
        if e[0] in "xu" and len(e) > 1:
            return chr(int(e[1:], 16))
        return _JS_SIMPLE.get(e, e)

    return _JS_ESC.sub(rep, s)


def _list_records(page: str) -> list[dict] | None:
    m = _LIST_INPUT.search(page)
    if not m:
        return None
    data = json.loads(htmllib.unescape(m.group(1)))
    return data if isinstance(data, list) else None


def _detail_record(page: str) -> dict | None:
    m = _DETAIL_VAR.search(page)
    if not m:
        return None
    try:
        data = json.loads(_js_unescape(m.group(1)))
    except json.JSONDecodeError:
        return None
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    return None


def _portal(company: CompanyRef, host: str) -> str:
    """Portal name from a known URL on the same host (/jobs/{portal} or ?pagename=), else
    Zoho's default 'Careers'."""
    for u in (company.careers_url, company.api_endpoint):
        if not u:
            continue
        p = urlsplit(u)
        if (p.hostname or "").lower() != host:
            continue
        if m := re.match(r"/jobs/([^/?#]+)", p.path):
            return m[1]
        if page := parse_qs(p.query).get("pagename"):
            return page[0]
    return "Careers"


def _experience(value) -> tuple[str | None, float | None, float | None]:
    """Work_Experience is a short picklist/text: '1-3 years', '5+ years', '1+', '8 years',
    'Fresher'. Only these literal shapes are parsed; anything else stays raw."""
    raw = clean(value)
    if not raw:
        return None, None, None
    s = raw.lower()
    if m := re.fullmatch(
        r"(\d{1,2}(?:\.\d)?)\s*(?:-|–|to)\s*(\d{1,2}(?:\.\d)?)\s*(?:years?|yrs?)?", s
    ):
        lo, hi = float(m[1]), float(m[2])
        return (raw, lo, hi) if lo <= hi else (raw, None, None)
    if m := re.fullmatch(r"(\d{1,2}(?:\.\d)?)\s*\+\s*(?:years?|yrs?)?", s):
        return raw, float(m[1]), None
    if m := re.fullmatch(r"(\d{1,2}(?:\.\d)?)\s*(?:years?|yrs?)", s):
        return raw, float(m[1]), None
    if s in ("fresher", "freshers"):
        return raw, 0.0, 0.0
    return raw, None, None


class ZohoRecruitAdapter:
    name = "zoho_recruit"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Zoho Recruit" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        host = company.board_token.strip().strip("/").lower()
        host = re.sub(r"^https?://", "", host).split("/")[0]
        portal = _portal(company, host)
        base = f"https://{host}/jobs/{portal}"
        r = await client.get_html(base)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {base}")
        try:
            records = _list_records(r.text)
        except json.JSONDecodeError as e:
            raise AdapterError(f"unparseable jobs list on {base}: {e}") from e
        if records is None:
            raise AdapterError(f"no embedded jobs list (input#jobs) on {base}")

        out, details = [], 0
        for rec in records:
            if rec.get("Publish") is False and rec.get("Is_Locked") is True:
                continue  # Zoho can keep a filled vacancy visible on the public board.
            jid = clean(rec.get("id"))
            if not jid:
                continue
            url = f"{base}/{jid}"
            detail = None
            if "Job_Description" not in rec and jid in company.known_ids:
                out.append(known_job(jid, url, rec))  # description stored: no detail request
                continue
            if "Job_Description" not in rec:
                d = await client.get_html(url, detail=True)
                details += 1
                if d.status_code == 200:
                    detail = _detail_record(d.text)
            out.append(RawJob(source_id=jid, source_url=url, listing=rec, detail=detail))
        self.last_note = (
            f"{len(out)} jobs on {base} ({details} detail pages fetched; "
            "no server-side country filter)"
        )
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        rec = {**raw.listing, **(raw.detail or {})}

        def s(key: str) -> str | None:
            v = rec.get(key)
            return (
                clean(v) if isinstance(v, str | int | float) and not isinstance(v, bool) else None
            )

        loc_parts = [s("City"), s("State"), s("Country")]
        loc_raw = ", ".join(p for p in loc_parts if p) or None
        remote = rec.get("Remote_Job")
        if remote is None:
            remote = rec.get("Remote_Option")
        workplace = "remote" if remote is True else None
        loc = parse_location(loc_raw, workplace)
        # The record's own fields are structured; prefer them over string parsing.
        loc.city = s("City") or loc.city
        loc.state = s("State") or loc.state
        loc.country = s("Country") or loc.country

        dept = rec.get("Client_Name")  # labelled "Department Name" in Zoho Recruit layouts
        dept_name = clean(dept.get("name")) if isinstance(dept, dict) else None

        opened = s("Date_Opened")
        exp_raw, exp_lo, exp_hi = _experience(s("Work_Experience"))
        # Some portals use numeric "Minimum Experience" (Experience) / "Maximum Experience".
        lo_s, hi_s = s("Experience"), s("Maximum_Experience")
        num = re.compile(r"\d{1,2}(?:\.\d+)?")
        if exp_raw is None and any(x and num.fullmatch(x) for x in (lo_s, hi_s)):
            exp_raw, exp_lo, exp_hi = parse_experience(
                structured=(
                    lo_s if lo_s and num.fullmatch(lo_s) else None,
                    hi_s if hi_s and num.fullmatch(hi_s) else None,
                )
            )

        sal_raw = s("Salary")
        sal = parse_salary_text(sal_raw)
        if sal_raw and sal.min is None and s("Currency"):  # numeric salary + record currency
            with_cur = parse_salary_text(f"{s('Currency')} {sal_raw}")
            if with_cur.min is not None:
                sal = with_cur
                sal.raw = sal_raw

        html = s("Job_Description")
        return Job(
            job_id=raw.source_id,
            company_name=company.name,
            role_title=s("Posting_Title") or s("Job_Opening_Name"),
            department=dept_name,
            posted_date=(parse_date(opened) if opened and _ISO_DAY.fullmatch(opened) else None),
            posted_date_raw=opened,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(s("Job_Type")),
            experience_raw=exp_raw,
            experience_min_years=exp_lo,
            experience_max_years=exp_hi,
            salary_raw=sal.raw,
            salary_min=sal.min,
            salary_max=sal.max,
            salary_currency=sal.currency,
            salary_period=sal.period,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="Zoho Recruit",
            source_url=raw.source_url,
        )
