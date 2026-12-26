"""SAP SuccessFactors Recruiting Marketing (RMK) career sites, server-rendered HTML only.

Site base: origin of `careers_url` plus an optional brand path segment
(e.g. careers.payu.in/PayU, jobs.careerswith-us.com/verse). When the careers URL has no brand but
the site's job links use a brand segment named like the company (jobs.teradyne.com/Universal-Robots
for "Universal Robots"), that brand is used so other brands' jobs are not attributed to the company.

List:   GET {base}/search/?q=&startrow=N  -> table rows (tr.data-row) or tiles (li.job-tile) with
        title link, location, date, department. Paged by the "Results a – b of N" /
        "Showing a to b of N" label (page size varies per site).
Fallback when the search page renders results client-side (the new "jobs-search" widget calls
POST /services/recruiting/v1/jobs, which robots.txt disallows): job URLs from {origin}/sitemap.xml.
Detail: GET {base}/job/{slug}/{id}/ -> schema.org JobPosting microdata + ".joblayouttoken"
        label/value blocks (site-specific labels such as "Work Model", "Salary Range").

Country filter (config.yaml scrape.countries): applied to the list row's location text; rows whose
country can't be determined are fetched and dropped only if the job page names another country.
Legacy career{N}.successfactors.com sites (and jobs.sap.com) disallow crawling in robots.txt.
"""

from __future__ import annotations

import re
from datetime import date
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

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
    parse_experience,
    parse_human_date,
    parse_location,
    parse_salary_text,
    workplace_from_text,
)  # fmt: skip
from jobhunt.adapters.schema_org import microdata_job_posting
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed
from jobhunt.settings import load_user_config

MAX_LIST_PAGES = 400
SITEMAP_PROBE = 5  # give up on sitemap mode if this many job pages in a row carry no job data
_RESERVED_PATHS = {
    "",
    "search",
    "go",
    "job",
    "content",
    "sitemap.xml",
    "talentcommunity",
    "viewalljobs",
}
_LEGACY_HOST = re.compile(r"(^|\.)career\d*\.successfactors\.(com|eu)$|^jobs\.sap\.com$", re.I)
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}  # fmt: skip
# java.util.Date.toString(), used by RMK microdata: "Fri Oct 30 00:00:00 UTC 2026"
_JAVA_DATE = re.compile(
    r"^[A-Z][a-z]{2} ([A-Z][a-z]{2}) (\d{1,2}) \d{2}:\d{2}:\d{2} [A-Z]{2,5} (\d{4})$"
)
# ISO 3166-1 alpha-2: RMK location strings end with the country code ("Odense, DK").
_ISO2_SRC = (
    "AE=United Arab Emirates;AR=Argentina;AT=Austria;AU=Australia;BD=Bangladesh;BE=Belgium;"
    "BG=Bulgaria;BH=Bahrain;BR=Brazil;CA=Canada;CH=Switzerland;CL=Chile;CN=China;CO=Colombia;"
    "CR=Costa Rica;CZ=Czech Republic;DE=Germany;DK=Denmark;EG=Egypt;ES=Spain;FI=Finland;"
    "FR=France;GB=United Kingdom;GR=Greece;HK=Hong Kong;HU=Hungary;ID=Indonesia;IE=Ireland;"
    "IL=Israel;IN=India;IT=Italy;JP=Japan;KE=Kenya;KR=South Korea;KW=Kuwait;LK=Sri Lanka;"
    "LT=Lithuania;LU=Luxembourg;MA=Morocco;MX=Mexico;MY=Malaysia;NG=Nigeria;NL=Netherlands;"
    "NO=Norway;NP=Nepal;NZ=New Zealand;OM=Oman;PE=Peru;PH=Philippines;PK=Pakistan;PL=Poland;"
    "PR=Puerto Rico;PT=Portugal;QA=Qatar;RO=Romania;RS=Serbia;SA=Saudi Arabia;SE=Sweden;"
    "SG=Singapore;SK=Slovakia;TH=Thailand;TR=Turkey;TW=Taiwan;UA=Ukraine;UK=United Kingdom;"
    "US=United States;UY=Uruguay;VN=Vietnam;ZA=South Africa"
)
_ISO2 = dict(x.split("=") for x in _ISO2_SRC.split(";"))
# ISO 3166-1 alpha-3, as used in job URL slugs by some RMK sites (careers.wipro.com).
_ISO3_SRC = (
    "ARE=AE;ARG=AR;AUS=AU;AUT=AT;BEL=BE;BGD=BD;BRA=BR;CAN=CA;CHE=CH;CHL=CL;CHN=CN;COL=CO;"
    "CZE=CZ;DEU=DE;DNK=DK;EGY=EG;ESP=ES;FIN=FI;FRA=FR;GBR=GB;HKG=HK;HUN=HU;IDN=ID;IND=IN;"
    "IRL=IE;ISR=IL;ITA=IT;JPN=JP;KOR=KR;LKA=LK;LUX=LU;MEX=MX;MYS=MY;NLD=NL;NOR=NO;NZL=NZ;"
    "PER=PE;PHL=PH;POL=PL;PRT=PT;QAT=QA;ROU=RO;SAU=SA;SGP=SG;SWE=SE;THA=TH;TUR=TR;TWN=TW;"
    "USA=US;VNM=VN;ZAF=ZA"
)
_ISO3 = {k: _ISO2[v] for k, v in (x.split("=") for x in _ISO3_SRC.split(";"))}
_COUNT = re.compile(r"(\d[\d,]*)\s*(?:–|—|-|to)\s*(\d[\d,]*)\s+of\s+(\d[\d,]*)")
_UNAVAILABLE = re.compile(r"not available at this time|job (?:is )?no longer available", re.I)


_NUMERIC_DATE = re.compile(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4}|\d{2})")  # 2-digit year = 20yy


def site_date(value: str | None, order: str | None = None) -> date | None:
    """RMK dates: Java Date strings, 'Nov 5, 2026' / '27 Nov 2026', or a numeric d/m/y that only
    one reading makes valid (e.g. 13/10/2026), or whose order was proven for the whole site
    (`order` = 'dmy' / 'mdy', see numeric_date_order). Otherwise ambiguous numeric dates -> None."""
    s = clean(value)
    if not s:
        return None
    if m := _JAVA_DATE.match(s):
        mon = _MONTHS.get(m[1].lower())
        try:
            return date(int(m[3]), mon, int(m[2])) if mon else None
        except ValueError:
            return None
    if d := parse_human_date(s):
        return d
    if m := _NUMERIC_DATE.fullmatch(s):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y = y + 2000 if y < 100 else y
        if a > 12 >= b or (order == "dmy" and a <= 12 and b <= 12):
            day, mon = a, b
        elif b > 12 >= a or (order == "mdy" and a <= 12 and b <= 12):
            mon, day = a, b
        else:
            return None
        try:
            return date(y, mon, day)
        except ValueError:
            return None
    return None


def numeric_date_order(values: list[str | None]) -> str | None:
    """'dmy' if some date on the site has a day > 12 in first position and none in second
    (one template renders every date the same way); 'mdy' for the converse; else None."""
    first = second = False
    for v in values:
        if v and (m := _NUMERIC_DATE.fullmatch(v.strip())):
            first |= int(m[1]) > 12
            second |= int(m[2]) > 12
    if first != second:
        return "dmy" if first else "mdy"
    return None


def _date_text(raw: RawJob) -> str | None:
    d = raw.detail or {}
    return clean(
        raw.listing.get("date")
        or (d.get("props") or {}).get("date")
        or (d.get("labels") or {}).get("Date")
        or (_label(d.get("labels") or {}, r"^post(ing|ed)( start)? date$") or (None, None))[1]
    )


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _site(company: CompanyRef) -> tuple[str, str] | None:
    """(origin, brand path or ''). A legacy SuccessFactors-hosted token wins over careers_url
    (which then points at the company's own, non-RMK careers page)."""
    if company.board_token and "|" in company.board_token:
        host = company.board_token.split("|")[0]
        if _LEGACY_HOST.search(host):
            return f"https://{host}", ""
    for url in (company.careers_url, company.api_endpoint):
        if not url or not url.startswith("http"):
            continue
        p = urlsplit(url)
        if not p.hostname:
            continue
        first = p.path.strip("/").split("/")[0] if p.path.strip("/") else ""
        brand = "" if first.lower() in _RESERVED_PATHS or "." in first else first
        return f"{p.scheme}://{p.netloc}", brand
    return None


def _text(node) -> str | None:
    if node is None:
        return None
    return clean(re.sub(r"\s+", " ", node.text(separator=" ").replace("\xa0", " ")))


def parse_list_page(html: str, origin: str) -> tuple[list[dict], int | None]:
    tree = HTMLParser(html)
    rows: list[dict] = []
    for tr in tree.css("tr.data-row"):
        a = tr.css_first("a.jobTitle-link")
        if a is None or not a.attributes.get("href"):
            continue
        rows.append(
            {
                "url": urljoin(origin + "/", a.attributes["href"]),
                "title": _text(a),
                "location": _text(tr.css_first(".jobLocation")),
                "date": _text(tr.css_first(".jobDate")),
                "department": _text(tr.css_first(".jobDepartment")),
                "facility": _text(tr.css_first(".jobFacility")),
                "shifttype": _text(tr.css_first(".jobShifttype")),
            }
        )
    for li in tree.css("li.job-tile"):
        a = li.css_first("a.jobTitle-link")
        href = (a.attributes.get("href") if a else None) or li.attributes.get("data-url")
        if not href:
            continue
        row = {"url": urljoin(origin + "/", href), "title": _text(a)}
        for div in li.css(".section-field"):
            classes = (div.attributes.get("class") or "").split()
            field = classes[1] if len(classes) > 1 else None
            val = div.css_first('[id$="-value"]')
            if field and field not in row and val is not None:
                row[{"dept": "department"}.get(field, field)] = _text(val)
        rows.append(row)
    total = None
    for el in tree.css(".paginationLabel, #tile-search-results-label"):
        if m := _COUNT.search(_text(el) or ""):
            total = int(m[3].replace(",", ""))
            break
    return rows, total


def parse_job_page(html: str) -> dict | None:
    """{'md': microdata, 'props': {propertyid: text}, 'labels': {label: text},
    'description_html': str|None}; None when the page says the job isn't available."""
    tree = HTMLParser(html)
    for tag in tree.css("script, style"):
        tag.decompose()
    shell = tree.css_first(".jobDisplayShell") or tree.body
    if shell is None:
        return None
    if _UNAVAILABLE.search(shell.text() or "") and not tree.css_first(".joblayouttoken"):
        return None
    md = microdata_job_posting(tree.html) or {}
    props: dict[str, str] = {}
    labels: dict[str, str] = {}
    descs: list[str] = []  # some sites split the description over several tokens
    for tok in tree.css(".joblayouttoken"):
        lab_el = tok.css_first(".joblayouttoken-label")
        label = _text(lab_el)
        label = label.rstrip(":").strip() if label else None
        val_el = tok.css_first("[data-careersite-propertyid]")
        if val_el is None:
            spans = [
                s
                for s in tok.css("span")
                if "joblayouttoken-label" not in (s.attributes.get("class") or "")
                and "rtltextaligneligible" in (s.attributes.get("class") or "")
            ]
            val_el = spans[0] if spans else None
        if val_el is None:
            continue
        pid = val_el.attributes.get("data-careersite-propertyid")
        is_desc = (
            pid == "description"
            or _DESCRIPTION_LABEL.match(label or "")
            or val_el.attributes.get("itemprop") == "description"
        )
        if is_desc:
            if (val_el.text() or "").replace("\u034f", "").strip():
                descs.append(val_el.html)
            continue
        value = _text(val_el)
        if not value:
            continue
        if pid and pid not in props:
            props[pid] = value
        if label and label not in labels:
            labels[label] = value
    desc_html = "\n".join(descs) or md.get("description")
    # A page with text but no title token is still a job page (Knorr-Bremse puts the title inside the
    # text): the title then comes from the list row.
    if not (
        desc_html
        or md.get("title")
        or props.get("title")
        or labels.get("Title")
        or labels.get("Job Title")
    ):
        return None
    return {"md": md, "props": props, "labels": labels, "description_html": desc_html}


def _country_of(text: str | None) -> str | None:
    """Country from an RMK location string: trailing ISO-2 code, else a recognised name."""
    if not text:
        return None
    last = re.sub(r"\s*\+\s*\d+\s+more.*$", "", text).split(",")[-1].strip()
    if re.fullmatch(r"[A-Z]{2}", last) and last in _ISO2:
        return _ISO2[last]
    return parse_location(text).country


def _slug_country(url: str | None) -> str | None:
    """Country from the site's own ISO-3 code at the end of the job URL slug
    (".../job/Cebu-Developer-PHL-6000/123/" -> Philippines). Usually right, not always: a few
    Wipro jobs located in India carry another country's code."""
    slug = url.rstrip("/").split("/")[-2] if url and url.count("/") >= 2 else ""
    m = re.search(r"-([A-Z]{3})(?:-[0-9A-Z]+)?$", slug)
    return _ISO3.get(m[1]) if m else None


def _code_country(code: str | None) -> str | None:
    c = (code or "").strip()
    if c.upper() in _ISO2 and len(c) == 2:
        return _ISO2[c.upper()]
    return COUNTRIES.get(c.lower()) if c else None


# Token labels that head the job text. Sites without property ids on their tokens name it only here
# (Sansera, Jubilant: "Job Description"; Jubilant's French pages: "Description de l’emploi").
_DESCRIPTION_LABEL = re.compile(r"^(job )?description$|^description de l['’]emploi$", re.I)


def _label(labels: dict[str, str], pattern: str) -> tuple[str, str] | None:
    rx = re.compile(pattern, re.I)
    for k, v in labels.items():
        if rx.search(k):
            return k, v
    return None


class SuccessFactorsAdapter:
    name = "successfactors"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "SAP SuccessFactors" and _site(company) is not None

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        site = _site(company)
        if site is None:
            raise AdapterError("no SuccessFactors career site URL")
        origin, brand = site
        host = urlsplit(origin).hostname or ""
        if _LEGACY_HOST.search(host):
            raise AdapterError(
                f"{host} is a SuccessFactors-hosted career site whose robots.txt disallows "
                "crawling (no company RMK site known)"
            )
        countries = [
            c.lower() for c in (load_user_config().get("scrape") or {}).get("countries") or []
        ]

        async def get(url: str, detail: bool = False):
            try:
                return await client.get_html(url, detail=detail)
            except RobotsDisallowed as e:
                raise AdapterError(str(e)) from e

        def search_url(base: str, start: int) -> str:
            return f"{base}/search/?q=&startrow={start}"

        base = f"{origin}/{brand}" if brand else origin
        r = await get(search_url(base, 0))
        rows, total = parse_list_page(r.text, origin) if r.status_code == 200 else ([], None)
        if not rows and brand:  # careers_url path wasn't a brand site: use the site root
            brand, base = "", origin
            r = await get(search_url(base, 0))
            rows, total = parse_list_page(r.text, origin) if r.status_code == 200 else ([], None)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {search_url(base, 0)}")
        if rows and not brand:
            brands = {urlsplit(x["url"]).path.strip("/").split("/")[0] for x in rows}
            match = [b for b in brands if _norm(b) in (_norm(company.name), _norm(company.slug))]
            if match and len(brands) > 1:
                brand = match[0]
                base = f"{origin}/{brand}"
                r = await get(search_url(base, 0))
                rows, total = parse_list_page(r.text, origin) if r.status_code == 200 else ([], 0)

        mode = "search pages"
        if rows:
            seen = {x["url"] for x in rows}
            start, pages = len(rows), 1
            while total and start < total and pages < MAX_LIST_PAGES:
                p = await get(search_url(base, start))
                if p.status_code != 200:
                    break
                batch, _ = parse_list_page(p.text, origin)
                new = [x for x in batch if x["url"] not in seen]
                if not new:
                    break
                seen.update(x["url"] for x in new)
                rows += new
                start += len(batch)
                pages += 1
        else:
            mode = "sitemap.xml (search results are rendered client-side via robots-disallowed /services/)"
            sm = await get(f"{origin}/sitemap.xml")
            if sm.status_code != 200:
                raise AdapterError(
                    f"no server-rendered job list on {base}/search/ and HTTP {sm.status_code} "
                    "from sitemap.xml"
                )
            prefix = f"{origin}/{brand}/job/" if brand else None
            urls = [
                u
                for u in dict.fromkeys(
                    re.findall(r"<loc>\s*([^<\s]+/job/[^<\s]+)\s*</loc>", sm.text)
                )
                if prefix is None or u.startswith(prefix)
            ]
            rows = [{"url": u} for u in urls]
            total = len(rows)

        listed = len(rows)
        slug_skipped = 0
        if countries:
            rows = [x for x in rows if (_country_of(x.get("location")) or "").lower() in countries
                    or _country_of(x.get("location")) is None]  # fmt: skip
            if mode != "search pages":
                # sitemap rows carry no location: skip pages whose URL code names another
                # country instead of fetching them (Wipro: ~1,060 requests/run; costs the rare
                # job whose URL code disagrees with its page, e.g. 3 of 5,512 on 2026-11-29)
                keep = [x for x in rows
                        if (c := _slug_country(x["url"])) is None or c.lower() in countries]  # fmt: skip
                slug_skipped = len(rows) - len(keep)
                rows = keep

        out: list[RawJob] = []
        empty_streak = 0
        dropped = unavailable = 0
        for row in rows:
            num = m[1] if (m := re.search(r"/(\d+)/?(?:\?.*)?$", row["url"])) else None
            if (num or row["url"]) in company.known_ids:
                # Description already stored: no page request. This also bypasses the
                # sitemap "no page, drop the row" rule and the job-page country filter
                # below; the job passed that filter on the run that stored it.
                out.append(known_job(num or row["url"], row["url"], row))
                continue
            p = await get(row["url"], detail=True)
            detail = parse_job_page(p.text) if p.status_code == 200 else None
            if detail is None:
                unavailable += 1
                empty_streak += 1
                if mode != "search pages" and not out and empty_streak >= SITEMAP_PROBE:
                    raise AdapterError(
                        f"{origin}: job list and job pages are rendered client-side from "
                        "/services/ (disallowed by robots.txt); sitemap job pages carry no job data"
                    )
                if mode != "search pages" or p.status_code != 200:
                    continue  # nothing literal to report for this URL
            else:
                empty_streak = 0
            raw = RawJob(
                source_id=num,
                source_url=row["url"],
                listing=row,
                detail=detail,
            )
            if countries and detail is not None:
                c = self._country(raw)
                if c is not None and c.lower() not in countries:
                    dropped += 1
                    continue
            out.append(raw)
        note = f"{mode}: {listed} listed" + (
            f" (site says {total})" if total and total != listed else ""
        )
        if countries:
            note += f"; {len(rows)} after country filter on list location"
            if slug_skipped:
                note += f" ({slug_skipped} skipped by the country code in the job URL)"
            if dropped:
                note += f", {dropped} dropped by job-page country"
        if unavailable:
            note += f"; {unavailable} job pages unavailable/unparsed"
        if order := numeric_date_order([_date_text(r) for r in out]):
            for r in out:  # derived, not source data: lets normalize() read d/m vs m/d
                r.listing["_numeric_date_order"] = order
            note += f"; numeric dates proven {order} for this site"
        self.last_note = note
        return out

    # ---------------------------------------------------------------- normalize helpers

    @staticmethod
    def _location(raw: RawJob):
        row, d = raw.listing, raw.detail or {}
        md, props = d.get("md") or {}, d.get("props") or {}
        loc_raw = row.get("location") or props.get("location")
        if not loc_raw:
            parts = [md.get(k) for k in ("addressLocality", "addressRegion", "addressCountry")]
            loc_raw = md.get("streetAddress") or ", ".join(x for x in parts if x) or None
        if not loc_raw:  # label/value tokens on the job page ("City:", "State/Province:")
            labels = d.get("labels") or {}
            parts = [
                (_label(labels, rx) or (None, None))[1]
                for rx in (r"^city$", r"^(state|province|state/province|region)$", r"^country")
            ]
            loc_raw = ", ".join(x for x in parts if x) or None
        return loc_raw, md, props

    def _country(self, raw: RawJob) -> str | None:
        loc_raw, md, props = self._location(raw)
        country = _country_of(loc_raw)
        for code in (md.get("addressCountry"), props.get("country")):
            country = country or _code_country(code)
        return country or _slug_country(raw.source_url)

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        row, d = raw.listing, raw.detail or {}
        labels: dict[str, str] = d.get("labels") or {}
        loc_raw, md, props = self._location(raw)

        wp = _label(labels, r"work ?model|workplace|work ?mode|work arrangement|remote")
        workplace = (normalize_workplace(wp[1]) or workplace_from_text(wp[1])) if wp else None
        loc = parse_location(loc_raw, workplace)
        loc.country = self._country(raw)
        if loc.city is None:
            loc.city = clean(md.get("addressLocality") or props.get("city"))

        date_raw = _date_text(raw)
        posted = site_date(date_raw, row.get("_numeric_date_order"))
        if posted is None and md.get("datePosted"):
            date_raw, posted = md["datePosted"], site_date(md["datePosted"])
        closing_raw = clean(md.get("validThrough"))

        emp = _label(labels, r"employment type|job type|position type|contract type|employee type")
        emp_val = (emp[1] if emp else None) or row.get("shifttype") or props.get("shifttype")
        sal = _label(labels, r"salary|compensation|pay range|\bctc\b")
        salary = parse_salary_text(sal[1] if sal else None)
        exp = _label(labels, r"experience")
        exp_raw, exp_lo, exp_hi = (
            parse_experience(f"{exp[0]}: {exp[1]}") if exp else (None, None, None)
        )
        if exp and exp_raw is None:
            exp_raw = exp[1]  # stated but not a parseable range: keep the literal text
        html = d.get("description_html")
        return Job(
            job_id=raw.source_id or raw.source_url,
            company_name=company.name,
            role_title=clean(
                md.get("title")
                or props.get("title")
                or labels.get("Title")
                or labels.get("Job Title")
                or row.get("title")
            ),
            department=clean(
                row.get("department")
                or props.get("department")
                or props.get("dept")
                or (_label(labels, r"^(department|function)$") or (None, None))[1]
            ),
            posted_date=posted,
            posted_date_raw=clean(date_raw),
            closing_date=site_date(closing_raw),
            closing_date_raw=closing_raw,
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(emp_val),
            experience_raw=exp_raw,
            experience_min_years=exp_lo,
            experience_max_years=exp_hi,
            salary_raw=salary.raw,
            salary_min=salary.min,
            salary_max=salary.max,
            salary_currency=salary.currency,
            salary_period=salary.period,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="SAP SuccessFactors",
            source_url=raw.source_url,
        )
