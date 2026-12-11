"""Phenom People career sites (hosted on the company's own domain).

Everything comes from server-rendered HTML pages that embed `phApp.ddo = {...}` JSON:

Site base: GET company.careers_url, follow redirects, take the page's `"baseUrl"` on the same
           host (e.g. https://careers.abb/global/en/).
List:      GET {base}search-results?sortBy=Most%20recent&qcountry={value}[&from={N}]
           -> ddo.eagerLoadRefineSearch.{totalHits, data.jobs (10 per page), data.aggregations}
           A company override can set api_endpoint to a brand-specific search page at {base}.
           Note: `from=N&s=1` (the site's own pager) drops the qcountry filter; `from=N` alone
           keeps it.
           Always with sortBy=Most%20recent (default relevance order is unstable across pages).
Detail:    GET {base}job/{jobId} -> ddo.jobDetail.data.job (description HTML, applyUrl, ...)
           plus <link rel=canonical> for the human URL; JSON-LD JobPosting as a fallback.
           RawJob.detail = {"job": <ddo jobDetail job>, "jsonld": <JSON-LD JobPosting>}.

robots.txt on Phenom sites only disallows */apply, */jobcart, */px-widgets etc.; the pages
used here are allowed. The POST /widgets API is not used.

Country filter (config.yaml scrape.countries): the `country` aggregation of the unfiltered
search page gives the facet values (full names like "India", or ISO-3 codes like "IND" on
some tenants); each matching value is passed as `qcountry`. No match -> fetch all + note.

Group sites shared by several companies (e.g. jobs.proximus.com for Route Mobile) expose a
`company` facet; when one of its values equals the company name, only those jobs are kept.

Dates: `postedDate` from the ddo (ISO timestamp). JSON-LD `datePosted` on these pages often
differs (looks like an SEO refresh date) and is not used. Internal fields such as Cisco's
`compensationRange` or Quest Global's `Salary_Grid_*` are not shown on the job page and are
not used as salary.
"""

from __future__ import annotations

import json
import re
from urllib.parse import quote, urlsplit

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
    parse_date,
    parse_experience,
    parse_location,
    unescape_html,
    workplace_from_text,
)
from jobhunt.adapters.schema_org import job_posting
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed
from jobhunt.settings import load_user_config

MAX_PAGES = 400  # safety stop (10 jobs per page)

# Codes some tenants use as `country` facet values instead of names.
_COUNTRY_CODES = {"india": {"IND", "IN"}, "united states": {"USA", "US"},
                  "united kingdom": {"GBR", "GB", "UK"}, "germany": {"DEU", "DE"},
                  "singapore": {"SGP", "SG"}, "canada": {"CAN", "CA"},
                  "australia": {"AUS", "AU"}}  # fmt: skip
_ISO3_NAMES = {"ind": "India", "usa": "United States", "gbr": "United Kingdom",
               "deu": "Germany", "sgp": "Singapore", "can": "Canada",
               "aus": "Australia", "bel": "Belgium", "nld": "Netherlands",
               "fra": "France", "esp": "Spain"}  # fmt: skip
_SKIP_VALUES = {"", "unspecified", "other", "n/a", "na", "none"}


def _ddo(html: str) -> dict | None:
    i = html.find("phApp.ddo = ")
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html[i + len("phApp.ddo = ") :])
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _site_base(html: str, final_url: str) -> str | None:
    host = urlsplit(final_url).netloc.lower()
    for u in re.findall(r'"baseUrl"\s*:\s*"(https?://[^"]+)"', html):
        if urlsplit(u).netloc.lower() == host:
            return u if u.endswith("/") else u + "/"
    # fallback: /{country}/{lang}/ prefix of the page path
    m = re.match(r"^(/[a-z]{2,10}/[a-z]{2})(?:/|$)", urlsplit(final_url).path)
    if m:
        return f"{urlsplit(final_url).scheme}://{host}{m[1]}/"
    return None


def _aggs(search: dict) -> dict[str, dict]:
    data = search.get("data") or {}
    return {
        a.get("field"): a.get("value") or {}
        for a in data.get("aggregations") or []
        if isinstance(a, dict)
    }


def _country_values(facet: dict, countries: list[str]) -> list[str]:
    out = []
    for c in countries:
        names = {c.lower()} | {x.lower() for x in _COUNTRY_CODES.get(c.lower(), set())}
        if c.lower() == "united states":
            names.add("united states of america")
        out += [v for v in facet if v.lower() in names and v not in out]
    return out


def _canonical(html: str) -> str | None:
    node = HTMLParser(html).css_first('link[rel="canonical"]')
    return clean(node.attributes.get("href")) if node else None


def _val(v) -> str | None:
    s = clean(v)
    return None if s is None or s.lower() in _SKIP_VALUES else s


def _city(v: str | None) -> str | None:
    """Some tenants put 'Remote' / 'Multiple Locations' in the city field."""
    return None if v and re.search(r"\b(remote|multiple|various)\b", v, re.I) else v


class PhenomAdapter:
    name = "phenom"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Phenom" and bool(company.careers_url)

    async def _get(self, client: PoliteClient, url: str):
        try:
            r = await client.get_html(url)
        except RobotsDisallowed as e:
            raise AdapterError(str(e)) from e
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        return r

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        countries = (load_user_config().get("scrape") or {}).get("countries") or []
        try:
            home = await client.get_html(company.careers_url)
        except RobotsDisallowed as e:
            raise AdapterError(str(e)) from e
        # careers_url may be a stale landing page (404) that still renders the Phenom shell;
        # otherwise fall back to the /{site}/{lang}/ prefix of its path.
        base = _site_base(home.text, home.url) or _site_base("", company.careers_url)
        if not base:
            raise AdapterError(f"no Phenom site base found on {home.url} (HTTP {home.status_code})")
        search_url = company.api_endpoint or f"{base}search-results"
        if not search_url.startswith(base) or urlsplit(search_url).query:
            raise AdapterError(f"invalid Phenom search page {search_url} for {base}")

        async def search(qcountry: str | None, start: int) -> dict:
            # A stable sort: the default relevance order shifts between page requests
            # (Cisco: 317 listed -> 311 unique); "Most recent" gave 317/317.
            params = ["sortBy=Most%20recent"]
            if qcountry:
                params.append(f"qcountry={quote(qcountry)}")
            if start:
                params.append(f"from={start}")
            url = search_url + "?" + "&".join(params)
            r = await self._get(client, url)
            ddo = _ddo(r.text) or {}
            res = ddo.get("eagerLoadRefineSearch")
            if not isinstance(res, dict) or res.get("status") not in (None, 200):
                raise AdapterError(f"no eagerLoadRefineSearch data on {url}")
            return res

        first = await search(None, 0)
        self.partial = False
        aggs = _aggs(first)
        notes = []
        values: list[str | None]
        if countries and "country" in aggs:
            values = _country_values(aggs["country"], countries)
            if not values:
                notes.append(f"country facet has no value for {countries}; 0 jobs")
        elif countries:
            values = [None]
            notes.append(f"no country facet; fetched all locations for {countries}")
        else:
            values = [None]
            notes.append("no country filter configured")

        listings: dict[str, dict] = {}
        for v in values:
            res = first if v is None else await search(v, 0)
            total = res.get("totalHits") or 0
            seen = 0
            before = len(listings)
            for _ in range(MAX_PAGES):
                batch = (res.get("data") or {}).get("jobs") or []
                if not batch:
                    break
                for j in batch:
                    key = j.get("jobSeqNo") or j.get("jobId")
                    if key:
                        listings.setdefault(key, j)
                seen += len(batch)
                if seen >= total:
                    break
                res = await search(v, seen)
            got = len(listings) - before
            if got < total:
                self.partial = True
            label = f"qcountry={v}: " if v is not None else ""
            expected = aggs["country"].get(v) if v is not None else None
            notes.append(
                f"{label}{total} listed"
                + (f" (facet said {expected})" if expected not in (None, total) else "")
                + (f", only {got} unique collected" if got < total else "")
            )

        brand = {k.lower(): k for k in aggs.get("company") or {}}
        if len(brand) > 1 and company.name.lower() in brand:
            name = brand[company.name.lower()]
            before = len(listings)
            listings = {k: j for k, j in listings.items() if j.get("company") == name}
            notes.append(f"kept {len(listings)}/{before} with company={name!r}")

        out: list[RawJob] = []
        ids: set[str] = set()
        for key, j in listings.items():
            jid = clean(j.get("jobId")) or key
            if jid in ids:
                continue
            ids.add(jid)
            url = f"{base}job/{quote(jid)}"
            if jid in company.known_ids:  # description already stored: no detail request
                out.append(known_job(jid, url, j))
                continue
            job = ld = None
            try:
                r = await client.get_html(url, detail=True)
            except RobotsDisallowed:
                r = None
            if r is not None and r.status_code == 200:
                ddo = _ddo(r.text) or {}
                job = ((ddo.get("jobDetail") or {}).get("data") or {}).get("job") or None
                canonical = _canonical(r.text)
                if canonical and urlsplit(canonical).netloc == urlsplit(base).netloc:
                    url = canonical
                ld = job_posting(r.text)
            out.append(
                RawJob(
                    source_id=jid,
                    source_url=url,
                    listing=j,
                    detail={"job": job, "jsonld": ld} if job or ld else None,
                )
            )
        self.last_note = "; ".join(notes) + f"; {len(out)} jobs"
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        d = (raw.detail or {}).get("job") or {}
        ld = (raw.detail or {}).get("jsonld") or {}

        def get(k):
            v = d.get(k)
            return v if v not in (None, "", []) else p.get(k)

        locs = []
        for x in get("multi_location") or []:
            s = x.get("location") if isinstance(x, dict) else x
            if clean(s):
                locs.append(clean(s))
        loc_raw = "; ".join(dict.fromkeys(locs)) or clean(get("location"))
        primary = parse_location(clean(get("location")) or loc_raw)

        country = _val(get("country"))
        if country:
            country = _ISO3_NAMES.get(country.lower()) or COUNTRIES.get(country.lower()) or country
        remote_text = _val(get("RemoteType") or get("remoteType"))
        workplace = workplace_from_text(remote_text)
        if workplace is None and (_val(get("remoteValue")) or "").lower() == "yes":
            workplace = "remote"
        if workplace is None:
            workplace = primary.workplace_type

        # `experience` is a short label on some tenants ("2-4 Years") and a whole HTML section
        # on others (Quest Global); keep the raw text only when it is short.
        exp = _val(
            html_to_text(get("experience"))
            if "<" in str(get("experience") or "")
            else get("experience")
        )
        exp_raw, exp_min, exp_max = parse_experience(exp) if exp else (None, None, None)
        if exp_raw is None and exp and len(exp) <= 60:
            exp_raw = exp

        html = d.get("description") or unescape_html(ld.get("description"))
        posted_raw = clean(get("postedDate"))
        closing_raw = clean(d.get("expiryDate"))
        return Job(
            job_id=raw.source_id,
            company_name=company.name,
            role_title=clean(get("title")),
            department=_val(get("category")),
            posted_date=parse_date(posted_raw),
            posted_date_raw=posted_raw,
            closing_date=parse_date(closing_raw),
            closing_date_raw=closing_raw,
            location_raw=loc_raw,
            city=_city(_val(get("city"))) or primary.city,
            state=_val(get("state")) or primary.state,
            country=country or primary.country,
            workplace_type=workplace,
            employment_type=normalize_employment_type(_val(get("type")) or _val(get("jobType"))),
            experience_raw=exp_raw,
            experience_min_years=exp_min,
            experience_max_years=exp_max,
            description_html=html,
            description_text=html_to_text(html),
            apply_url=clean(get("applyUrl")) or raw.source_url,
            source_platform="Phenom",
            source_url=raw.source_url,
        )
