"""RippleHire: public career-site endpoints on {company}.ripplehire.com.

List:   POST /candidate/candidatejobsearch  form careerSiteUrlParams={page, pagesize, token, ...}
Detail: GET  /candidate/candidatejobdetail?token=..&jobSeq=..  (full description, posting date)

board_token is stored by discovery as "{host}|{career-site token}".
"""

from __future__ import annotations

import json
import re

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
    parse_human_date,
    parse_location,
)  # fmt: skip
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient

PAGE = 100
MAX_PAGES = 100
_EXP = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\s*$", re.I)


def split_token(board_token: str | None) -> tuple[str, str] | None:
    if not board_token or "|" not in board_token:
        return None
    host, token = board_token.split("|", 1)
    return (host.strip(), token.strip()) if host.strip() and token.strip() else None


class RippleHireAdapter:
    name = "ripplehire"

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "RippleHire" and split_token(company.board_token) is not None

    def _page_url(self, host: str, token: str, seq: str) -> str:
        return f"https://{host}/candidate/?token={token}&source=CAREERSITE#detail/job/{seq}"

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        host, token = split_token(company.board_token)  # type: ignore[misc]
        url = f"https://{host}/candidate/candidatejobsearch"
        listing: list[dict] = []
        total = None
        for page in range(MAX_PAGES):
            params = {"page": page, "search": "*:*", "token": token,
                      "source": "CAREERSITE", "pagesize": PAGE}  # fmt: skip
            r = await client.post(
                url, form={"careerSiteUrlParams": json.dumps(params), "lang": "en"}
            )
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {url} (page {page})")
            d = r.json()
            if d.get("errorStatus") not in (None, "success"):
                raise AdapterError(f"{url} returned errorStatus={d.get('errorStatus')!r}")
            items = d.get("jobVoList") or []
            total = d.get("totalJobCount")
            listing += items
            if len(items) < PAGE or (total is not None and len(listing) >= total):
                break
        else:
            raise AdapterError(f"more than {MAX_PAGES * PAGE} jobs at {url}; stopped (partial)")
        if total is not None and len(listing) < total:
            raise AdapterError(f"list ended at {len(listing)} of {total} jobs at {url} (partial)")

        out: list[RawJob] = []
        for i, j in enumerate(listing, 1):
            seq = str(j.get("jobSeq") or j.get("jobId") or "")
            if not seq:
                continue
            if seq in company.known_ids:  # description stored: no detail request
                out.append(known_job(seq, self._page_url(host, token, seq), j))
                continue
            progress.stage(f"fetching job details {i}/{len(listing)}")
            detail = None
            dr = await client.get(
                f"https://{host}/candidate/candidatejobdetail"
                f"?token={token}&jobSeq={seq}&source=CAREERSITE&lang=en",
                detail=True,
            )
            if dr.status_code == 200:
                try:
                    detail = dr.json().get("jobVO")
                except ValueError:
                    detail = None
            out.append(RawJob(source_id=seq, source_url=self._page_url(host, token, seq),
                              listing=j, detail=detail))  # fmt: skip
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        j, d = raw.listing, raw.detail or {}

        def get(k):
            v = d.get(k)
            return v if v not in (None, "", "\u0000") else j.get(k)

        def place(k):  # RippleHire returns the form placeholder "Select Location" when unset
            v = clean(get(k))
            return None if v and v.lower() == "select location" else v

        loc = parse_location(place("locations") or place("jobLocation"))
        html_parts = [get("jobDesc")]
        if skills := get("jobSkills"):
            html_parts.append(f"<h3>Skills</h3>{skills}")
        html = "\n".join(p for p in html_parts if p) or None

        # posted date: the career-site publish timestamp, else the labelled jobPostingDate
        pub = (d.get("publishDetails") or {}).get("CAREER_SITE")
        posted_raw = pub or clean(get("jobPostingDate"))
        posted = parse_date(pub) if pub else parse_human_date(clean(get("jobPostingDate")))

        exp_raw = clean(get("jobReqExp"))
        lo = hi = None
        if exp_raw and (m := _EXP.match(exp_raw)):
            lo, hi = float(m[1]), float(m[2])

        return Job(
            job_id=raw.source_id or "",
            company_name=company.name,
            role_title=clean(get("jobTitle")),
            posted_date=posted,
            posted_date_raw=posted_raw,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(clean(get("jobTypeCustom3"))),
            experience_raw=exp_raw,
            experience_min_years=lo,
            experience_max_years=hi,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="RippleHire",
            source_url=raw.source_url,
        )
