"""Darwinbox candidate portal ({tenant}.darwinbox.in|.com/ms/candidatev2/{companyId}/careers).

List:   POST https://{host}/ms/candidateapi/job/alljobs?companyId={cid}
        body {"companyId": cid, "page": n, "sort_option": "new", "limit": 10} -> $.data[]
Detail: GET  https://{host}/ms/candidateapi/job/{id}?companyId={cid} -> $.message.job (has `jd`)
Page:   https://{host}/ms/candidatev2/{cid}/careers/jobDetails/{id}

`cid` is "main" unless the tenant hosts several companies (HFCL: 604761d854807); it is read from
the discovered api_endpoint (?companyId=) or careers_url (/candidatev2/{cid}/).

Shapes are from discovery's browser captures. Plain HTTP clients (any UA, incl. the project UA)
get Cloudflare's "Attention Required / you have been blocked" 403 on /ms/candidateapi/*; the
adapter reports that as an AdapterError and does not try to get around it.

posted_on / job_posting.careers.{from,to} are epoch *seconds* at midnight / end of day in the
tenant's timezone (detail `timezone`, e.g. Asia/Kolkata); dates are only derived when that
timezone is present, otherwise only the raw value is kept.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    known_job,
    normalize_employment_type,
    parse_experience,
    parse_location,
    parse_salary_text,
)  # fmt: skip
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed

PAGE = 10  # the size the portal itself requests
MAX_PAGES = 100
PERIODS = {"annual": "year", "yearly": "year", "monthly": "month", "hourly": "hour"}


def _company_id(company: CompanyRef) -> str:
    for src, rx in (
        (company.api_endpoint, r"[?&]companyId=([A-Za-z0-9]+)"),
        (company.careers_url, r"/candidatev2/([A-Za-z0-9]+)/"),
    ):
        if src and (m := re.search(rx, src)) and m[1] != "error":
            return m[1]
    return "main"


def _check(r, url: str) -> None:
    if r.status_code == 403 and "cloudflare" in r.text.lower():
        raise AdapterError(
            f"Darwinbox API blocked by Cloudflare bot protection (HTTP 403) at {url}; not bypassed"
        )
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code} from {url}")


def _epoch_date(value, tz_name: str | None) -> date | None:
    if value in (None, "") or not tz_name:
        return None
    try:
        return datetime.fromtimestamp(int(value), ZoneInfo(tz_name)).date()
    except (TypeError, ValueError, OverflowError, OSError, ZoneInfoNotFoundError):
        return None


def _blank(v) -> bool:
    return v in (None, "", "0", 0)


class DarwinboxAdapter:
    name = "darwinbox"
    # No live fixture: on 2026-11-27 Cloudflare started returning 403 to every
    # /ms/candidateapi/* request from this IP (after discovery had captured responses).
    unverified_reason = "Darwinbox API returns Cloudflare 403 block page; not bypassed"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Darwinbox" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        host = company.board_token
        if not re.fullmatch(r"[a-z0-9-]+\.darwinbox\.(in|com)", host or ""):
            raise AdapterError(f"unexpected Darwinbox token {host!r} (expected tenant host)")
        cid = _company_id(company)
        list_url = f"https://{host}/ms/candidateapi/job/alljobs?companyId={cid}"
        items: list[dict] = []
        try:
            for page in range(1, MAX_PAGES + 1):
                body = {"companyId": cid, "page": page, "sort_option": "new", "limit": PAGE}
                r = await client.post(list_url, json_body=body)
                _check(r, list_url)
                batch = (r.json() or {}).get("data") or []
                items += batch
                if len(batch) < PAGE:
                    break
            out = []
            refused = False
            for it in items:
                jid = it.get("id")
                if not jid:
                    continue
                page_url = f"https://{host}/ms/candidatev2/{cid}/careers/jobDetails/{jid}"
                if str(jid) in company.known_ids:  # description stored: no detail request
                    out.append(known_job(str(jid), page_url, it))
                    continue
                detail = None
                d_url = f"https://{host}/ms/candidateapi/job/{jid}?companyId={cid}"
                # Cloudflare may allow the list but refuse job pages: stop asking after the first
                # refusal. Jobs saved without a description are asked for again on the next run.
                d = None if refused else await client.get(d_url, detail=True)
                refused = refused or d.status_code == 403
                if d and d.status_code == 200 and d.is_json:
                    detail = ((d.json() or {}).get("message") or {}).get("job")
                    if not isinstance(detail, dict):  # Aragen sends a list here
                        detail = None
                out.append(
                    RawJob(
                        source_id=str(jid),
                        source_url=page_url,
                        listing=it,
                        detail=detail,
                    )
                )
        except RobotsDisallowed as e:
            raise AdapterError(str(e)) from e
        self.last_note = f"companyId={cid}; {len(out)} jobs (no server-side country filter used)"
        if refused:
            self.last_note += "; job pages refused (HTTP 403), so descriptions are missing"
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        it = raw.listing
        dt = raw.detail or {}

        def get(*keys):
            for k in keys:
                for src in (dt, it):
                    v = src.get(k)
                    if not _blank(v) and v != []:
                        return v
            return None

        locs = get("officelocations_without_area", "tool_tip_locations") or []
        if isinstance(locs, str):
            locs = [locs]
        locs = [re.sub(r"\s*\r?\n?\s*,", ",", str(x)).strip() for x in locs if clean(x)]
        loc_raw = "; ".join(locs) or clean(get("locations"))
        loc = parse_location(loc_raw, "remote" if get("is_remote") in (1, "1", True) else None)
        loc.country = loc.country or clean(get("country"))

        tz = clean(dt.get("timezone"))
        posting = ((get("job_posting") or {}).get("careers")) or {}
        posted_raw = get("posted_on") or posting.get("from")
        closing_raw = posting.get("to")

        exp_from, exp_to = it.get("experience_from"), it.get("experience_to")
        if exp_from not in (None, "") or exp_to not in (None, ""):
            _, lo, hi = parse_experience(structured=(exp_from, exp_to))
            exp_raw = clean(get("experience")) or f"{exp_from}-{exp_to} years"
        elif m := re.fullmatch(
            r"\s*(\d{1,2})\s*-\s*(\d{1,2})\s*years?\s*", str(get("experience") or ""), re.I
        ):  # detail payloads carry only the display string ("8 - 15 Years")
            exp_raw, lo, hi = m[0].strip(), float(m[1]), float(m[2])
        else:
            exp_raw = lo = hi = None

        salary_raw = salary_min = salary_max = currency = period = None
        s_min, s_max = get("salary_min"), get("salary_max")
        if s_min is not None or s_max is not None:
            currency = clean(get("salary_currency"))
            salary_raw = (
                clean(get("salary_range")) or f"{currency or ''} {s_min or ''}-{s_max or ''}"
            )
            try:
                salary_min = float(s_min) if s_min is not None else None
                salary_max = float(s_max) if s_max is not None else None
            except (TypeError, ValueError):
                parsed = parse_salary_text(salary_raw)
                salary_min, salary_max = parsed.min, parsed.max
            period = PERIODS.get((clean(get("salary_timeframe")) or "").lower())

        html = dt.get("jd") or None
        return Job(
            job_id=raw.source_id,
            company_name=company.name,
            role_title=clean(get("title", "designation_display_name", "designation_name")),
            department=clean(get("department_name_only", "department", "department_name")),
            posted_date=_epoch_date(posted_raw, tz),
            posted_date_raw=str(posted_raw) if posted_raw is not None else None,
            closing_date=_epoch_date(closing_raw, tz),
            closing_date_raw=str(closing_raw) if closing_raw is not None else None,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(clean(get("emp_type_name", "emp_type"))),
            experience_raw=exp_raw,
            experience_min_years=lo,
            experience_max_years=hi,
            salary_raw=salary_raw,
            salary_min=salary_min,
            salary_max=salary_max,
            salary_currency=currency,
            salary_period=period,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="Darwinbox",
            source_url=raw.source_url,
        )
