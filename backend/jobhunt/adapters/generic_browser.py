"""Generic adapter for career sites that only render jobs as HTML.

Config: adapters/custom_configs/{slug}.yaml with `type: browser`:

    list_url: https://example.com/careers          # page that lists jobs (rendered with Playwright)
    job_link_regex: '^https://example\\.com/careers/job/[^/?#]+'   # which links are job pages
    max_jobs: 200
    render_detail: false     # true if job pages need JavaScript
    render_list: true        # false: list pages are server-rendered, fetch them with plain GET
    paging:                  # optional: more list pages, until one adds no new job links
      url: https://example.com/careers?page={page}
      start: 2
      max_pages: 50
    selectors:               # optional CSS selectors used when a page has no schema.org JobPosting
      title: h1
      location: .job-location
      department: .dept
      posted_date: .posted   # parsed only if unambiguous (e.g. '5 Nov 2026')
      description: .job-description

Detail extraction order per job page: schema.org JobPosting (JSON-LD / microdata) -> selectors
-> <h1> for the title only. Nothing else is guessed: unknown fields stay null.
"""

from __future__ import annotations

import contextlib
import re
from urllib.parse import urljoin, urlsplit

from playwright.async_api import Browser, async_playwright
from playwright.async_api import TimeoutError as PWTimeout
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    fallback_job_id,
    html_to_text,
    normalize_employment_type,
    parse_date,
    parse_human_date,
    parse_location,
)  # fmt: skip
from jobhunt.adapters.custom_json import load_config
from jobhunt.adapters.schema_org import job_posting, posting_location
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed
from jobhunt.discovery.platforms import is_forbidden_host
from jobhunt.settings import get_settings

_PW = None
_BROWSER: Browser | None = None


async def shutdown_browser() -> None:
    global _PW, _BROWSER
    if _BROWSER:
        with contextlib.suppress(Exception):
            await _BROWSER.close()
    if _PW:
        with contextlib.suppress(Exception):
            await _PW.stop()
    _PW = _BROWSER = None


class GenericBrowserAdapter:
    name = "generic_browser"
    priority = 10  # last resort

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return load_config(company.slug, "browser") is not None

    async def _get_browser(self) -> Browser:
        global _PW, _BROWSER
        if _BROWSER is None or not _BROWSER.is_connected():
            _PW = _PW or await async_playwright().start()
            _BROWSER = await _PW.chromium.launch()
        return _BROWSER

    async def _render(self, client: PoliteClient, url: str) -> tuple[str, str]:
        if hasattr(client, "rendered"):  # test replay
            got = client.rendered(url)
            if got is None:
                raise AdapterError(f"no recorded render for {url}")
            return got
        final_url, html = await self._render_live(client, url)
        if hasattr(client, "save_rendered"):  # fixture recording
            client.save_rendered(url, final_url, html)
        return final_url, html

    async def _render_live(self, client: PoliteClient, url: str) -> tuple[str, str]:
        verdict = await client.robots.check(url)
        if not verdict.allowed:
            raise RobotsDisallowed(url, verdict.reason)
        browser = await self._get_browser()
        ua = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{browser.version} Safari/537.36 {get_settings().user_agent}"
        )
        ctx = await browser.new_context(user_agent=ua, locale="en-IN")
        try:
            page = await ctx.new_page()
            await client.limiter.wait(url)
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            with contextlib.suppress(PWTimeout):
                await page.wait_for_load_state("networkidle", timeout=12_000)
            with contextlib.suppress(Exception):
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await page.wait_for_timeout(1500)
            return page.url, await page.content()
        finally:
            await ctx.close()

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        cfg = load_config(company.slug, "browser")
        if cfg is None:
            raise AdapterError(f"no custom_configs/{company.slug}.yaml (type: browser)")
        rx = re.compile(cfg["job_link_regex"])
        links: list[str] = []

        async def collect(url: str) -> int:
            """Add job links found on one list page; returns how many were new."""
            if cfg.get("render_list", True):
                final, page = await self._render(client, url)
            else:  # server-rendered list: a plain polite GET is enough
                r = await client.get_html(url)
                if r.status_code != 200:
                    raise AdapterError(f"HTTP {r.status_code} from list page {url}")
                final, page = r.url, r.text
            before = len(links)
            for a in HTMLParser(page).css("a[href]"):
                href = urljoin(final, a.attributes.get("href") or "").split("#")[0]
                if rx.search(href) and not is_forbidden_host(href) and href not in links:
                    links.append(href)
            return len(links) - before

        await collect(cfg["list_url"])
        pages = 1
        paging = cfg.get("paging") or {}
        max_jobs = int(cfg.get("max_jobs", 200))
        if paging.get("url") and links:
            # next pages until one adds no new job links (or the caps are reached)
            for n in range(int(paging.get("start", 2)), int(paging.get("max_pages", 50)) + 1):
                if len(links) >= max_jobs:
                    break
                pages += 1
                if await collect(paging["url"].format(page=n)) == 0:
                    break
        where = cfg["list_url"] + (f" (+{pages - 1} more list pages)" if pages > 1 else "")
        self.last_note = f"{len(links)} job links on {where}" + (
            f" (capped at {max_jobs})" if len(links) > max_jobs else ""
        )
        final_url = cfg["list_url"]
        if not links:
            raise AdapterError(f"no links matching {cfg['job_link_regex']!r} on {final_url}")
        trusted_selectors = bool((cfg.get("selectors") or {}).get("title"))
        out, rejected, fetch_failed = [], 0, 0
        for link in links[:max_jobs]:
            try:
                if cfg.get("render_detail"):
                    _, page_html = await self._render(client, link)
                else:
                    r = await client.get_html(link)
                    if r.status_code != 200:
                        fetch_failed += 1
                        continue
                    page_html = r.text
            except RobotsDisallowed:
                fetch_failed += 1
                continue
            posting = job_posting(page_html)
            if not posting and not trusted_selectors:
                rejected += 1  # no structured job data and no reviewed selectors: don't guess
                continue
            attachments = [
                urljoin(link, a.attributes.get("href") or "")
                for a in HTMLParser(page_html).css("a[href]")
                if re.search(r"\.(pdf|docx?|txt)(\?|$)", a.attributes.get("href") or "", re.I)
            ]
            out.append(
                RawJob(
                    source_id=None,
                    source_url=link,
                    listing=posting or {},
                    page_html=page_html,
                    attachments=list(dict.fromkeys(attachments))[:5],
                )
            )
        self.last_note += (
            f"; {len(out)} pages with schema.org JobPosting"
            + ("/reviewed selectors" if trusted_selectors else "")
            + (f", {rejected} links skipped (no structured job data)" if rejected else "")
        )
        self.partial = len(links) > max_jobs or fetch_failed > 0
        if links and not out:
            raise AdapterError(
                f"{len(links)} candidate links but none carried schema.org JobPosting data; "
                "needs reviewed CSS selectors in the config"
            )
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        cfg = load_config(company.slug, "browser") or {}
        sel = cfg.get("selectors") or {}
        p = raw.listing  # schema.org JobPosting if the page had one
        tree = HTMLParser(raw.page_html or "")

        def pick(name: str, html: bool = False) -> str | None:
            css = sel.get(name)
            if not css:
                return None
            node = tree.css_first(css)
            if node is None:
                return None
            return node.html if html else clean(node.text(separator=" "))

        title = clean(p.get("title")) or pick("title")
        desc_html = p.get("description") or pick("description", html=True)
        loc = parse_location(posting_location(p) if p else pick("location"))
        posted_raw = p.get("datePosted") or pick("posted_date")
        posted = parse_date(posted_raw) if p.get("datePosted") else parse_human_date(posted_raw)
        ident = p.get("identifier")
        if isinstance(ident, dict):
            ident = ident.get("value")
        org_id = clean(ident) if isinstance(ident, str | int) else None
        path_id = re.search(r"(\d{4,})", urlsplit(raw.source_url or "").path)
        return Job(
            job_id=org_id
            or (path_id[1] if path_id else fallback_job_id(company.name, raw.source_url)),
            company_name=company.name,
            role_title=title,
            department=pick("department"),
            posted_date=posted,
            posted_date_raw=clean(posted_raw),
            closing_date=parse_date(p.get("validThrough")),
            closing_date_raw=clean(p.get("validThrough")),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type
            or ("remote" if p.get("jobLocationType") == "TELECOMMUTE" else None),
            employment_type=normalize_employment_type(
                p.get("employmentType") if isinstance(p.get("employmentType"), str) else None
            ),
            description_html=desc_html,
            description_text=html_to_text(desc_html),
            apply_url=clean(p.get("url")) or raw.source_url,
            source_platform="Custom (HTML)",
            source_url=raw.source_url,
            attachments=raw.attachments,
        )
