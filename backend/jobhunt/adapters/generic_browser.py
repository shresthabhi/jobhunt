"""Generic adapter for career sites that only render jobs as HTML.

Config: adapters/custom_configs/{slug}.yaml with `type: browser`:

    list_url: https://example.com/careers          # page that lists jobs (rendered with Playwright)
    job_link_regex: '^https://example\\.com/careers/job/[^/?#]+'   # which links are job pages
    render_detail: false     # true if job pages need JavaScript
    render_list: true        # false: list pages are server-rendered, fetch them with plain GET
    paging:                  # optional: more list pages, until one adds no new job links
      url: https://example.com/careers?page={page}   # or ...&offset={offset}
      start: 2
      size: 9                # page size, only for {offset} = (page - 1) * size
      next_selector: 'a[aria-label="Next page"]'   # recommended: present on every page but
                             # the last. Paging then ends where it disappears, and a page with
                             # no new links before that marks the run partial (nothing closed)
                             # instead of silently ending the list early.

No cap on the number of jobs or pages (a guard of 1000 list pages stops a site that repeats).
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

import asyncio
import contextlib
import re
from collections.abc import Callable
from datetime import timedelta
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
    known_job,
    normalize_employment_type,
    parse_date,
    parse_human_date,
    parse_location,
)  # fmt: skip
from jobhunt.adapters.custom_json import load_config
from jobhunt.adapters.schema_org import job_posting, posting_location
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed, rate_key, retry_after_seconds
from jobhunt.discovery.platforms import is_forbidden_host
from jobhunt.settings import browser_user_agent
from jobhunt.util import utcnow

PAGE_GUARD = 1000  # list pages; paging normally ends on a page with no new job links
PAGE_ITEMS = """selector => Array.from(document.querySelectorAll(selector),
    item => [item.getAttribute('href'), item.textContent.trim()])"""

_PW = None
_BROWSER: Browser | None = None
_BROWSER_LOCK = asyncio.Lock()


def link_base(tree: HTMLParser, page_url: str) -> str:
    """What the page's relative links are relative to: its <base href>, else its own URL."""
    node = tree.css_first("base[href]")
    return urljoin(page_url, node.attributes.get("href") or "") if node else page_url


def listing_total(tree: HTMLParser, spec: dict) -> int | None:
    node = tree.css_first(spec["css"])
    if node is None:
        return None
    value = node.attributes.get(spec["attr"]) if spec.get("attr") else node.text(strip=True)
    if value and spec.get("regex"):
        match = re.search(spec["regex"], value)
        value = match[1] if match else None
    return int(value) if value and value.isdecimal() else None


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

    def minimum_timeout_seconds(self, company: CompanyRef) -> int:
        cfg = load_config(company.slug, "browser") or {}
        return int(cfg.get("minimum_timeout_seconds", 0))

    async def _get_browser(self) -> Browser:
        global _PW, _BROWSER
        async with _BROWSER_LOCK:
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
        ctx = await browser.new_context(
            user_agent=browser_user_agent(browser.version), locale="en-IN"
        )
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

    @staticmethod
    async def _open_cards(page, spec: dict) -> None:
        """For lists whose text and link only show once a card is clicked (Moglix): open each card
        `spec.card`, and put the address and the `spec.text` HTML of its panel `spec.panel` on the
        card as `data-panel-url` / `data-panel-html`, where the card's fields can read them."""
        cards, panel = page.locator(spec["card"]), page.locator(spec["panel"])
        list_url = page.url
        opened = []
        for i in range(await cards.count()):
            await cards.nth(i).click(timeout=15_000)
            await panel.wait_for(timeout=15_000)
            await page.wait_for_function("u => location.href !== u", arg=list_url, timeout=15_000)
            parts = await page.locator(spec["text"]).evaluate_all(
                "els => els.map(e => e.innerHTML)"
            )
            opened.append([page.url, "\n".join(parts)])
            await page.keyboard.press("Escape")
            await panel.wait_for(state="detached", timeout=15_000)
            await page.wait_for_function("u => location.href === u", arg=list_url, timeout=15_000)
        await cards.evaluate_all(
            """(els, opened) => els.forEach((e, i) => {
                e.dataset.panelUrl = opened[i][0];
                e.dataset.panelHtml = opened[i][1];
            })""",
            opened,
        )

    @staticmethod
    async def _open_job_pages(
        page, spec: dict, indicator: str, wait: Callable, skip: Callable[[str], bool]
    ) -> None:
        """For lists where a click on a card leaves the list for a job page: open the page of each
        card whose job number isn't `skip`ped, and put its address, `spec.text` HTML (one selector
        or several, in order) and `spec.values` on the card as `data-panel-url`, `data-panel-html`
        and `data-panel-<name>`. `spec.id` is where the card has the number: a selector, or
        {attr, regex} of the card itself (TCS). Going back may land on page 1 (ManpowerGroup): then
        `spec.page_links` are the pager's numbers."""
        cards = page.locator(spec["card"])
        where = spec["id"] if isinstance(spec["id"], dict) else {"css": spec["id"]}

        async def read_codes() -> list[str]:
            texts = await cards.evaluate_all(
                """(els, [css, attr]) => els.map(e => {
                    const n = css ? e.querySelector(css) : e;
                    return (n && (attr ? n.getAttribute(attr) : n.textContent)) || '';
                })""",
                [where.get("css"), where.get("attr")],
            )
            if rx := where.get("regex"):
                texts = [m[1] if (m := re.search(rx, t)) else "" for t in texts]
            return [" ".join(t.split()) for t in texts]

        codes = await read_codes()
        number = int(re.search(r"\d+", await page.locator(indicator).first.text_content())[0])
        texts = [spec["text"]] if isinstance(spec["text"], str) else spec["text"]
        found: list[dict | None] = [None] * len(codes)
        for i, code in enumerate(codes):
            if skip(code):
                continue
            progress.stage(f"list page {number}: opening job {i + 1}/{len(codes)}")
            await wait(page.url)
            await cards.nth(i).click(timeout=15_000)
            on_page = re.search(spec.get("page_id_regex", ".*"), code)[0]
            shown = page.locator(spec["page_id"]).filter(has_text=on_page)  # not another job's page
            await shown.first.wait_for(timeout=20_000)
            await page.locator(texts[0]).first.wait_for(state="attached", timeout=20_000)
            found[i] = {"url": page.url} | {
                name: " ".join(await page.locator(css).all_text_contents())
                for name, css in (spec.get("values") or {}).items()
            }
            found[i]["html"] = "\n".join(
                [
                    f"<div>{part}</div>"
                    for css in texts
                    for part in await page.locator(css).evaluate_all(
                        "els => els.map(e => e.innerHTML)"
                    )
                ]
            )
            await page.go_back(timeout=20_000)
            await cards.first.wait_for(timeout=20_000)
            await GenericBrowserAdapter._go_to_page(page, spec.get("page_links"), indicator, number)
            # the pager shows the new number before the new cards have loaded
            for _ in range(200):
                if await read_codes() == codes:
                    break
                await page.wait_for_timeout(100)
            else:
                raise PWTimeout(f"list page {number} did not come back")
        await cards.evaluate_all(
            """(els, found) => els.forEach((e, i) => {
                for (const [k, v] of Object.entries(found[i] || {}))
                    e.setAttribute('data-panel-' + k, v);
            })""",
            found,
        )

    @staticmethod
    async def _go_to_page(page, links: str | None, indicator: str, number: int) -> None:
        """Click page numbers, each time the shown one closest to `number`, until it is current."""
        for _ in range(PAGE_GUARD):
            now = await page.locator(indicator).first.text_content()
            if int(re.search(r"\d+", now)[0]) == number:
                return
            if not links:
                raise AdapterError(f"going back left list page {number}")
            labels = [re.search(r"\d+", t) for t in await page.locator(links).all_text_contents()]
            shown = [(abs(int(m[0]) - number), i) for i, m in enumerate(labels) if m]
            await page.locator(links).nth(min(shown)[1]).click(timeout=15_000)
            await page.wait_for_function(
                "([css, old]) => { const e = document.querySelector(css);"
                " return e && e.textContent !== old; }",
                arg=[indicator, now],
                timeout=20_000,
            )
        raise AdapterError(f"could not return to list page {number}")

    async def _click_through(
        self,
        client: PoliteClient,
        url: str,
        paging: dict,
        collect: Callable[[str, str], int],
        skip: Callable[[str], bool] = lambda job_id: False,
    ) -> tuple[int, str | None]:
        """Collect rendered pages in one session and report any premature stop."""
        verdict = await client.robots.check(url)
        if not verdict.allowed:
            raise RobotsDisallowed(url, verdict.reason)
        browser = await self._get_browser()
        ctx = await browser.new_context(
            user_agent=browser_user_agent(browser.version), locale="en-IN"
        )
        pages = 0
        covered = False
        throttle = None
        host = rate_key(url)
        item_selector = paging["item_selector"]
        page_indicator = paging.get("page_indicator")
        max_pages = int(paging.get("max_pages", PAGE_GUARD))
        try:
            page = await ctx.new_page()

            def check_throttle(response):
                nonlocal throttle
                if (
                    response.status in (429, 503)
                    and response.request.resource_type in ("document", "xhr", "fetch")
                    and rate_key(response.url) == host
                ):
                    delay = retry_after_seconds(response.headers.get("retry-after"))
                    client.limiter.throttled(response.url, delay if delay is not None else 30)
                    throttle = f"HTTP {response.status}"

            async def items_changed(previous):
                await page.wait_for_function(
                    f"""([selector, previous]) => {{
                        const current = ({PAGE_ITEMS})(selector);
                        return current.length && JSON.stringify(current) !== JSON.stringify(previous);
                    }}""",
                    arg=[item_selector, previous],
                    timeout=20_000,
                )

            page.on("response", check_throttle)
            await client.limiter.wait(url)
            response = await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            if response and response.status >= 400:
                raise AdapterError(f"HTTP {response.status} from list page {url}")
            await items_changed([])
            if setup := paging.get("page_size"):
                select = page.locator(setup["selector"])
                value = str(setup["value"])
                if await select.input_value() != value:
                    await client.limiter.wait(page.url)
                    await select.select_option(value)
                    await page.wait_for_function(
                        """([selector, size]) => document.querySelectorAll(selector).length >= size""",
                        arg=[item_selector, int(value)],
                        timeout=20_000,
                    )

            while pages < max_pages:
                if throttle:
                    return pages, throttle
                if (opening := paging.get("open_card")) and opening.get("page_id"):
                    await self._open_job_pages(
                        page, opening, page_indicator, client.limiter.wait, skip
                    )
                    if throttle:
                        return pages, throttle
                elif opening:
                    await self._open_cards(page, opening)
                if not collect(page.url, await page.content()) and not page_indicator:
                    return pages, "page contained no new jobs"
                pages += 1
                end_selector = paging.get("end_selector")
                if end_selector and await page.locator(end_selector).count():
                    return pages, None
                next_button = page.locator(paging["next_click"]).first
                if not await next_button.count():
                    return pages, "Next control missing" if end_selector else None
                if pages == max_pages:
                    return pages, f"stopped at the {max_pages}-page guard"
                progress.stage(f"loading list page {pages + 1}")
                previous = (
                    await page.locator(page_indicator).first.text_content()
                    if page_indicator
                    else await page.evaluate(PAGE_ITEMS, item_selector)
                )
                shown = await page.evaluate(PAGE_ITEMS, item_selector)
                await client.limiter.wait(page.url)
                if not covered:
                    try:
                        await next_button.click(timeout=15_000)
                    except PWTimeout:  # e.g. a cookie banner lies over it: leave that unanswered
                        covered = True
                if covered:
                    await next_button.dispatch_event("click", timeout=15_000)
                if throttle:
                    return pages, throttle
                if page_indicator:
                    await page.wait_for_function(
                        """([selector, previous]) => {
                            const indicator = document.querySelector(selector);
                            return indicator && indicator.textContent !== previous;
                        }""",
                        arg=[page_indicator, previous],
                        timeout=20_000,
                    )
                    if opening and opening.get("page_id"):  # the cards load after the number
                        await items_changed(shown)
                else:
                    await items_changed(previous)
        except PWTimeout as exc:
            if pages:
                return pages, throttle or f"page {pages + 1} did not load"
            raise AdapterError(f"{throttle or 'no job rows loaded'} on {url}") from exc
        finally:
            await ctx.close()
        return pages, f"stopped at the {max_pages}-page guard"

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        cfg = load_config(company.slug, "browser")
        if cfg is None:
            raise AdapterError(f"no custom_configs/{company.slug}.yaml (type: browser)")
        rx = re.compile(cfg["job_link_regex"])
        links: dict[str, dict] = {}
        listing_only: dict[str, dict] = {}
        card = cfg.get("listing_only_links")
        card_rx = re.compile(card["url_regex"]) if card else None
        summary_cfg = cfg.get("list_summary") or {}
        paging = cfg.get("paging") or {}
        total = None
        has_next = True

        def collect_links(final: str, page: str) -> int:
            nonlocal total, has_next
            before = len(links)
            tree = HTMLParser(page)
            base = link_base(tree, final)
            if paging.get("total") and not links:
                total = listing_total(tree, paging["total"])
            if selector := paging.get("next_selector"):
                has_next = tree.css_first(selector) is not None
            for a in tree.css("a[href]"):
                href = urljoin(base, a.attributes.get("href") or "").split("#")[0]
                if is_forbidden_host(href) or href in links:
                    continue
                if not rx.search(href):
                    match = card_rx.search(href) if card_rx else None
                    if match and (title := a.css_first(card["title"])):
                        posting = {"title": title.text(strip=True), "identifier": match[1]}
                        if (css := card.get("employment_type")) and (
                            employment := a.css_first(css)
                        ):
                            posting["employmentType"] = employment.text(strip=True)
                        links[href] = {}
                        listing_only[href] = posting
                    continue
                summary = {}
                if summary_cfg and a.parent.tag == "h2":
                    row = a.parent.next
                    while row is not None and row.tag in ("-text", "#text"):
                        row = row.next
                    if row is not None and row.tag == "p":
                        posted = row.css_first(summary_cfg["date_selector"])
                        place = row.css_first(summary_cfg["location_selector"])
                        if date := parse_human_date(posted.text(strip=True) if posted else None):
                            summary = {"title": a.text(strip=True), "datePosted": date.isoformat()}
                            if place:
                                summary["jobLocation"] = {
                                    "address": {"addressLocality": place.text(strip=True)}
                                }
                links[href] = summary
            for loc in tree.css("loc"):  # list_url may be an XML sitemap
                href = loc.text(strip=True)
                if rx.search(href) and not is_forbidden_host(href):
                    links.setdefault(href, {})
            return len(links) - before

        async def collect(url: str) -> int:
            """Add job links found on one list page; returns how many were new."""
            if cfg.get("render_list", True):
                final, page = await self._render(client, url)
            else:  # server-rendered list: a plain polite GET is enough
                r = await client.get_html(url)
                if r.status_code != 200:
                    raise AdapterError(f"HTTP {r.status_code} from list page {url}")
                final, page = r.url, r.text
            return collect_links(final, page)

        stopped = None
        if paging.get("next_click"):
            pages, stopped = await self._click_through(
                client, cfg["list_url"], paging, collect_links
            )
        else:
            await collect(cfg["list_url"])
            pages = 1
        if not paging.get("next_click") and paging.get("url") and links:
            # next pages until one adds no new job links
            size = int(paging.get("size", 0) or 0)
            for n in range(int(paging.get("start", 2)), PAGE_GUARD + 1):
                if not has_next:
                    break
                pages += 1
                url = paging["url"].format(page=n, offset=(n - 1) * size)
                try:
                    added = await collect(url)
                    if added == 0 and cfg.get("render_list", True):
                        # A render can come back before the list loaded (seen on Cognizant:
                        # page 172 of 186 empty once, and the jobs after it were closed). One more
                        # try before treating the page as the end of the list.
                        added = await collect(url)
                except (AdapterError, RobotsDisallowed) as exc:
                    stopped = str(exc)
                    break
                if added == 0:
                    if paging.get("next_selector"):
                        stopped = f"no new jobs on page {n}"
                    break
            else:
                stopped = "pagination limit reached"
        where = cfg["list_url"] + (f" (+{pages - 1} more list pages)" if pages > 1 else "")
        self.last_note = f"{len(links)} job links on {where}"
        if paging.get("total"):
            self.last_note += (
                f"; {total} advertised" if total is not None else "; count unavailable"
            )
            if total != len(links):
                stopped = stopped or "listing count did not reconcile"
        if stopped:
            self.last_note += f"; pagination stopped: {stopped}"
        final_url = cfg["list_url"]
        if not links:
            raise AdapterError(f"no links matching {cfg['job_link_regex']!r} on {final_url}")
        trusted_selectors = bool((cfg.get("selectors") or {}).get("title"))
        out, rejected, fetch_failed, summaries = [], 0, 0, 0
        cutoff = (
            utcnow().date() - timedelta(days=int(summary_cfg["detail_days"]))
            if summary_cfg
            else None
        )
        details_paused = bool(summary_cfg and stopped in ("HTTP 429", "HTTP 503"))
        candidates = links.items()
        if summary_cfg:
            candidates = sorted(
                candidates, key=lambda entry: entry[1].get("datePosted", ""), reverse=True
            )
        for link, summary in candidates:
            if link in listing_only:
                out.append(RawJob(source_id=None, source_url=link, listing=listing_only[link],
                                  listing_only=True))  # fmt: skip
                summaries += 1
                continue
            posted = parse_date(summary.get("datePosted"))
            if (stored_id := company.known_urls.get(link)) is not None:
                # Description already stored: no page request (and no attachment downloads).
                # This adapter reads the job id from the page, so the stored id is handed back
                # as the listing's schema.org `identifier`: normalize() then gives the job the
                # same id. Without it the id would fall back to a URL number or hash, and
                # storage would see a "new" job and close the stored one.
                out.append(
                    known_job(
                        stored_id,
                        link,
                        {**summary, "identifier": stored_id},
                        listing_posted_date=posted,
                    )
                )
                summaries += 1
                continue
            if details_paused and not summary:
                fetch_failed += 1
                continue
            if summary and (details_paused or (cutoff and posted and posted < cutoff)):
                out.append(
                    RawJob(
                        source_id=None,
                        source_url=link,
                        listing=summary,
                        listing_only=True,
                        listing_posted_date=posted,
                    )
                )
                summaries += 1
                continue
            try:
                if cfg.get("render_detail"):
                    _, page_html = await self._render(client, link)
                else:
                    r = await client.get_html(link, detail=True, retry_on_throttle=not summary_cfg)
                    if r.status_code != 200:
                        if summary and r.status_code in (429, 503):
                            details_paused = True
                            out.append(
                                RawJob(
                                    source_id=None,
                                    source_url=link,
                                    listing=summary,
                                    listing_only=True,
                                    listing_posted_date=posted,
                                )
                            )
                            summaries += 1
                            continue
                        fetch_failed += 1
                        continue
                    page_html = r.text
            except (RobotsDisallowed, PWTimeout):  # one slow page must not end the run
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
            f"; {len(out) - summaries} pages with schema.org JobPosting"
            + ("/reviewed selectors" if trusted_selectors else "")
            + (f", {rejected} links skipped (no structured job data)" if rejected else "")
            + (f"; {summaries} jobs saved from the listing" if summaries else "")
            + ("; job detail requests paused after host throttling" if details_paused else "")
        )
        self.partial = fetch_failed > 0 or bool(
            cfg.get("partial") or stopped or (paging.get("total") and rejected)
        )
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
        loc = parse_location(posting_location(p) or pick("location"))
        posted_raw = p.get("datePosted") or pick("posted_date")
        posted = parse_date(posted_raw) if p.get("datePosted") else parse_human_date(posted_raw)
        ident = p.get("identifier")
        if isinstance(ident, dict):
            ident = ident.get("value")
        org_id = clean(ident) if isinstance(ident, str | int) else None
        pattern = cfg.get("title_id_regex")
        if not org_id and title and pattern and (match := re.search(pattern, title)):
            org_id = match[1]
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
