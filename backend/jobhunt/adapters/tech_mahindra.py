"""Tech Mahindra careers (careers.techmahindra.com), an ASP.NET WebForms site.

Lists:    GET /CurrentOpportunity.aspx (IT) and /BPSOpportunity.aspx (BPS): 12 cards a page.
          The next page is a form post back to the same address (`__EVENTTARGET` = pager link).
Job page: the card's button is a form post that makes the site remember the job for this visit
          (cookie); GET /JobDetails.aspx then shows it. There is no address per job: the links the
          site publishes carry a signature only it can make. Nothing personal is sent, and the
          button does not apply (that is a separate step behind a sign-in).

So both requests must run one after the other on the same client, and neither may come from or go
to the disk cache (every job has the same address). The page's title is compared with the card's,
so a mix-up leaves a job without text instead of giving it another job's.

Some jobs abroad answer "This job does not belong to your country"; they stay without text.
"""

from __future__ import annotations

import re

import httpx
from selectolax.lexbor import LexborHTMLParser, LexborNode

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    known_job,
    parse_date,
    parse_experience,
    parse_location,
)  # fmt: skip
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient

HOST = "careers.techmahindra.com"
LISTS = (f"https://{HOST}/CurrentOpportunity.aspx", f"https://{HOST}/BPSOpportunity.aspx")
JOB_PAGE = f"https://{HOST}/JobDetails.aspx"
PAGE_GUARD = 1000
_CARD = 'table[id$="DataListRecommended"] div.title2'
_NEXT = 'a[id*="rptPager"].page_disabled + a.page_enabled'
_LIVE = {"use_cache": False, "store": False}


def _text(node: LexborNode | None) -> str | None:
    return clean(re.sub(r"\s+", " ", node.text())) if node is not None else None


def _form(page: LexborHTMLParser) -> dict[str, str]:
    """The page's own form values, which every post back must return."""
    form = {
        i.attributes["name"]: i.attributes.get("value") or ""
        for i in page.css("input[type=hidden][name], input[type=text][name]")
    }
    for select in page.css("select[name]"):
        option = select.css_first("option[selected]") or select.css_first("option")
        form[select.attributes["name"]] = (option.attributes.get("value") or "") if option else ""
    return form


def _cards(page: LexborHTMLParser) -> list[dict]:
    cards = []
    for card in page.css(_CARD):
        code = card.css_first('input[id$="HdnJobCode"]')
        button = card.css_first("input[type=submit][name]")
        if code is None or not code.attributes.get("value"):
            continue
        facts = _text(card.css_first("p")) or ""
        found = re.search(r"Experience\s*:\s*(.*?)\s*Location\s*:\s*(.*)$", facts)
        skills = re.search(r"Skill Set\s*:\s*(.*?)\s*Experience\s*:", facts)
        cards.append(
            {
                "job_code": code.attributes["value"],
                "title": _text(card.css_first('div[style*="font-size: 13px"]')),
                "department": _text(card.css_first("span")),
                "skills": skills[1] if skills else None,
                "experience": found[1] if found else None,
                "location": found[2] if found else None,
                "button": button.attributes["name"] if button is not None else None,
            }
        )
    return cards


def _job_page(html: str) -> dict | None:
    """{title, facts: {label: value}, description_html}; None when the page shows no job."""
    page = LexborHTMLParser(html)
    section = page.css_first('[id$="JDSetion"]')
    if section is None:
        return None
    facts = {}
    for item in section.css("ul.skillset li"):
        label, value = _text(item.css_first("b")), _text(item.css_first("span"))
        if label and value:
            facts[label.rstrip(" :")] = value
    summary = None
    for heading in section.css("h3"):
        if _text(heading) == "Job Summary":
            summary = heading.parent.inner_html.replace(heading.html, "", 1).strip()
            break
    return {
        "title": _text(page.css_first('[id$="lblDesignationName"]')),
        "facts": facts,
        "description_html": summary if html_to_text(summary) else None,
    }


def _date(value: str | None):
    """The site writes the day first: 31/12/2026."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value or "")
    return parse_date(f"{m[3]}-{m[2]:0>2}-{m[1]:0>2}") if m else None


class TechMahindraAdapter:
    name = "tech_mahindra"

    def __init__(self) -> None:
        self.last_note: str | None = None
        self.partial = False

    def can_handle(self, company: CompanyRef) -> bool:
        return HOST in (company.careers_url or "")

    def minimum_timeout_seconds(self, company: CompanyRef) -> int:
        return 3600  # two requests per new job

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        jobs: dict[str, RawJob] = {}
        opened = failed = 0
        throttled = False
        for list_url in LISTS:
            r = await client.get_html(list_url, **_LIVE)
            if r.status_code != 200:
                raise AdapterError(f"HTTP {r.status_code} from {list_url}")
            for number in range(1, PAGE_GUARD + 1):
                page = LexborHTMLParser(r.text)
                form = _form(page)
                new = [c for c in _cards(page) if c["job_code"] not in jobs]
                if not new and number > 1:  # the pager went on but the jobs repeat
                    self.partial = True
                    break
                for card in new:
                    code = card["job_code"]
                    if code in company.known_ids:
                        jobs[code] = known_job(code, list_url, card)
                        continue
                    detail = None
                    if card["button"] and not throttled:
                        progress.stage(f"page {number}: fetching job {code}")
                        opened += 1
                        detail, throttled = await self._open(client, list_url, form, card)
                        failed += detail is None
                    jobs[code] = RawJob(
                        source_id=code, source_url=list_url, listing=card, detail=detail
                    )
                link = page.css_first(_NEXT)
                target = re.search(r"__doPostBack\('([^']+)'", link.attributes["href"] or "") if (
                    link is not None) else None  # fmt: skip
                if target is None:
                    break
                r = await client.request(
                    "POST", list_url, form={**form, "__EVENTTARGET": target[1]}, **_LIVE
                )
                if r.status_code != 200:
                    self.partial = True
                    break
            else:
                self.partial = True
        if not jobs:
            raise AdapterError("no job cards on either list; the page layout may have changed")
        self.last_note = (
            f"{len(jobs)} jobs; {opened} job pages opened"
            + (f", {failed} without text" if failed else "")
            + ("; stopped opening pages: the site asked to slow down" if throttled else "")
            + ("; incomplete listing" if self.partial else "")
        )
        return list(jobs.values())

    @staticmethod
    async def _open(
        client: PoliteClient, list_url: str, form: dict, card: dict
    ) -> tuple[dict | None, bool]:
        """(the job's page, whether the site asked us to slow down)."""
        try:
            for method, url, body in (
                ("POST", list_url, {**form, card["button"]: "Apply/Shortlist"}),
                ("GET", JOB_PAGE, None),
            ):
                r = await client.request(method, url, form=body, retry_on_throttle=False, **_LIVE)
                if r.status_code in (429, 503) or r.challenged:
                    return None, True
                if r.status_code != 200:
                    return None, False
        except httpx.TransportError:  # one page that won't load must not end the run
            return None, False
        detail = _job_page(r.text)
        if detail is None or detail["title"] != card["title"]:
            return None, False
        return detail, False

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        card, detail = raw.listing, raw.detail or {}
        facts = detail.get("facts") or {}
        place = re.sub(r"\s*\[(.+?)\]", r", \1", facts.get("Location") or card["location"] or "")
        loc = parse_location(place or None)
        experience = facts.get("Total Experience") or card["experience"]
        experience = re.sub(r"\.0+\b", "", experience or "") or None  # "5.00 to 15.00 Years"
        exp_raw, low, high = parse_experience(f"{experience} experience" if experience else None)
        text_html = detail.get("description_html")
        if text_html:
            extra = [("Skill set", "Skill Set"), ("Job reference", "Job Reference No")]
            text_html += "".join(
                f"<p>{label}: {facts[key]}</p>" for label, key in extra if facts.get(key)
            )
        posted, closing = facts.get("Job Post Date"), facts.get("Job Expiry Date")
        return Job(
            job_id=raw.source_id,
            company_name=company.name,
            role_title=card["title"],
            department=card["department"],
            posted_date=_date(posted),
            posted_date_raw=posted,
            closing_date=_date(closing),
            closing_date_raw=closing,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            experience_raw=exp_raw or experience,
            experience_min_years=low,
            experience_max_years=high,
            description_html=text_html,
            description_text=html_to_text(text_html),
            apply_url=raw.source_url,
            source_platform="Custom (HTML)",
            source_url=raw.source_url,
        )
