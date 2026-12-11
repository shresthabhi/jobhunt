"""SmartRecruiters public careers pages and their same-site HTML pagination."""

from __future__ import annotations

import re
from urllib.parse import quote, unquote, urlencode

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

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
    parse_location,
)  # fmt: skip
from jobhunt.adapters.custom_json import PAGE_GUARD
from jobhunt.adapters.schema_org import job_posting, posting_location
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed


class SmartRecruitersAdapter:
    name = "smartrecruiters"

    def __init__(self) -> None:
        self.partial = True
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "SmartRecruiters" and bool(company.board_token)

    def minimum_timeout_seconds(self, company: CompanyRef) -> int:
        return 1800  # Pagination can expose hundreds of job detail pages on a single host.

    async def _listing(self, company: CompanyRef, client: PoliteClient) -> dict[str, str]:
        token = company.board_token
        origin = "https://careers.smartrecruiters.com"
        url = f"{origin}/{token}"
        if company.careers_url and re.fullmatch(
            rf"{re.escape(url)}(?:/[\w-]+)?/?", company.careers_url, re.IGNORECASE
        ):
            url = company.careers_url.rstrip("/")
        path_prefix = url.removeprefix(origin)
        self.partial = True
        self.last_note = None
        r = await client.get_html(url, retry_on_throttle=False)
        if r.status_code != 200:
            raise AdapterError(f"HTTP {r.status_code} from {url}")
        link_rx = re.compile(
            rf"https://jobs\.smartrecruiters\.com/{re.escape(token)}/(\d+)(?:[-/][^\"'?\s<#]*)?",
            re.IGNORECASE,
        )

        def links_in(html: str) -> dict[str, str]:
            return {m[1]: m[0] for m in link_rx.finditer(html)}

        async def fragment(path: str, **query) -> str:
            if path.lower() not in {
                f"{path_prefix}/api/groups".lower(),
                f"{path_prefix}/api/more".lower(),
            }:
                raise AdapterError("unrecognized public pagination URL")
            target = f"{origin}{path}?{urlencode(query, quote_via=quote)}"
            response = await client.get_html(
                target, headers={"X-Requested-With": "XMLHttpRequest"}, retry_on_throttle=False
            )
            if response.status_code != 200:
                raise AdapterError(f"HTTP {response.status_code} from {target}")
            return response.text.strip()

        tree = HTMLParser(r.text)
        links = links_in(r.text)
        groups = tree.css_first(".js-openings-load[data-groups-pages]")
        flat = tree.css_first("ul.js-openings-load[data-more]")
        advertised = group_pages = pages_read = None
        try:
            if groups is not None:
                group_pages = int(groups.attributes["data-groups-pages"])
                if not 1 <= group_pages <= PAGE_GUARD:
                    raise AdapterError(f"unexpected location page count {group_pages}")
                advertised = 0
                section_nodes = groups.css(".js-group[data-qty]")
                if not section_nodes:
                    raise AdapterError("no location groups on the first page")
                pages_read = 1
                for page in range(1, group_pages):
                    html = await fragment(groups.attributes.get("data-more", ""), page=page)
                    links.update(links_in(html))
                    extra = HTMLParser(html).css(".js-group[data-qty]")
                    if not extra:
                        raise AdapterError(f"no location groups on page {page + 1}")
                    section_nodes.extend(extra)
                    pages_read += 1
                advertised = sum(int(node.attributes["data-qty"]) for node in section_nodes)
                incomplete_groups = 0
                for node in section_nodes:
                    group_links = links_in(node.html)
                    total = int(node.attributes["data-qty"])
                    more = node.css_first(".js-more[data-more][data-type][data-value]")
                    page = 0
                    while len(group_links) < total and more is not None:
                        if page >= PAGE_GUARD:
                            raise AdapterError("location pagination limit reached")
                        page += 1
                        html = await fragment(
                            more.attributes["data-more"],
                            type=more.attributes["data-type"],
                            value=unquote(more.attributes["data-value"]),
                            page=page,
                        )
                        new_links = links_in(html)
                        if not new_links.keys() - group_links.keys():
                            break
                        group_links.update(new_links)
                        links.update(new_links)
                    incomplete_groups += len(group_links) != total
                if incomplete_groups:
                    raise AdapterError(
                        f"{incomplete_groups} locations differ from advertised count"
                    )
                if len(links) > advertised:
                    raise AdapterError("unique requisitions exceed the advertised count")
            elif flat is not None and links:
                for page in range(1, PAGE_GUARD + 1):
                    html = await fragment(flat.attributes["data-more"], page=page)
                    if not html:
                        break
                    new_links = links_in(html)
                    if not new_links.keys() - links.keys():
                        raise AdapterError(f"no new jobs on job page {page + 1}")
                    links.update(new_links)
                else:
                    raise AdapterError("job pagination limit reached")
            else:
                raise AdapterError("employer listing pagination unavailable")
            self.partial = not links
            issue = None
        except (AdapterError, RobotsDisallowed, httpx.TransportError, ValueError) as exc:
            issue = str(exc)

        self.last_note = f"{len(links)} unique job links, " + (
            f"{advertised} advertised across locations"
            if advertised is not None
            else "board did not publish a total"
        )
        if group_pages is not None:
            self.last_note += f" ({pages_read or 0}/{group_pages} location pages)"
        if issue:
            self.last_note += f"; incomplete listing: {issue}"
        elif flat is not None:
            self.last_note += "; reached the final empty page"
        return links

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        links = await self._listing(company, client)
        out = []
        throttled = False
        for index, (jid, link) in enumerate(links.items(), 1):
            if jid in company.known_ids:
                # Description already stored: no page request. The listing has nothing but the
                # id and link, so the job goes back with an empty listing; storage keeps the
                # stored fields (listing-only) and it still counts toward len(links) below.
                out.append(known_job(jid, link))
                continue
            if throttled:  # host asked us to slow down: only known jobs can still be returned
                continue
            progress.stage(f"fetching job pages {index}/{len(links)}")
            try:
                page = await client.get_html(link, detail=True, retry_on_throttle=False)
            except (RobotsDisallowed, httpx.TransportError):
                continue
            if page.status_code in (429, 503):
                throttled = True
                continue
            if page.status_code != 200:
                continue
            post = job_posting(page.text)
            if not post or not post.get("title"):
                continue
            out.append(
                RawJob(
                    source_id=jid,
                    source_url=link,
                    listing=post,
                    page_html=page.text,
                )
            )
        if len(out) != len(links):
            self.partial = True
            self.last_note += f"; {len(out)}/{len(links)} job pages fetched"
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        parts = [p.get(k) for k in ("description", "responsibilities", "qualifications")]
        html = "\n".join(x for x in parts if x) or None
        loc = parse_location(posting_location(p))
        return Job(
            job_id=raw.source_id or raw.source_url,
            company_name=company.name,
            role_title=clean(p.get("title")),
            posted_date=parse_date(p.get("datePosted")),
            posted_date_raw=p.get("datePosted"),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(p.get("employmentType")),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=raw.source_url,
            source_platform="SmartRecruiters",
            source_url=raw.source_url,
        )
