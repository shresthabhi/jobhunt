"""Playwright page visits that collect platform evidence and job-like JSON network calls."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import BrowserContext, Response
from playwright.async_api import Error as PWError
from playwright.async_api import TimeoutError as PWTimeout

from jobhunt.crawl.polite import PoliteClient, rate_key
from jobhunt.discovery.jobjson import NON_JOB_URL, find_job_list, total_hint
from jobhunt.discovery.platforms import is_forbidden_host

log = logging.getLogger(__name__)

NAV_TIMEOUT_MS = 30_000
IDLE_TIMEOUT_MS = 12_000
MAX_JSON_BYTES = 5_000_000

IGNORED_NETWORK_HOSTS = re.compile(
    r"(google-analytics|googletagmanager|doubleclick|facebook|hotjar|segment|mixpanel|"
    r"clarity\.ms|hubspot|intercom|sentry|newrelic|nr-data|optimizely|cookielaw|onetrust|"
    r"cookiebot|zendesk|drift|amplitude|fullstory|linkedin|twitter|youtube|vimeo|adobedtm|"
    r"demdex|bing\.com|yandex|tiktok|clevertap|moengage|webengage|freshchat|tawk|zohopublic|"
    r"salesiq|parastorage|wixstatic)",
    re.I,
)

PAGE_SCRIPT = """
() => {
  const abs = (u) => { try { return new URL(u, location.href).href } catch { return null } };
  const txt = (el) => (el.innerText || el.getAttribute('aria-label') || el.title || '')
      .trim().replace(/\\s+/g, ' ').slice(0, 100);
  return {
    links: [...document.querySelectorAll('a[href]')]
      .map(a => [abs(a.getAttribute('href')), txt(a)]).filter(x => x[0]),
    iframes: [...document.querySelectorAll('iframe[src]')].map(f => abs(f.getAttribute('src'))),
    scripts: [...document.querySelectorAll('script[src]')].map(s => abs(s.getAttribute('src'))),
    forms: [...document.querySelectorAll('form[action]')].map(f => abs(f.getAttribute('action'))),
    text: document.body ? document.body.innerText.slice(0, 4000) : '',
    hasPassword: !!document.querySelector('input[type=password]'),
    title: document.title || '',
  };
}
"""

JOB_API_PATH = re.compile(
    r"(api|rest|graphql|search|wday/cxs|candidate).*/(jobs?|postings?|requisitions?|openings?|"
    r"vacanc(y|ies)|positions?|job-?search|joblist|careers?)(/|$)|/(jobs?|postings?)\.json$",
    re.I,
)

URL_IN_HTML = re.compile(r"https?://[^\s\"'<>\\)]+")

BLOCK_TITLES = re.compile(
    r"^(just a moment|attention required|access denied|403 forbidden|request rejected|"
    r"are you a robot|security check|pardon our interruption|client challenge)",
    re.I,
)
CAPTCHA_HOSTS = re.compile(r"challenges\.cloudflare\.com|hcaptcha\.com|recaptcha/api2/bframe", re.I)


@dataclass
class JsonHit:
    url: str
    method: str
    post_data: str | None
    status: int
    json_path: str
    items: int
    total: int | None
    sample_keys: list[str]
    sample: dict


@dataclass
class PageObs:
    requested_url: str
    final_url: str | None = None
    status: int | None = None
    title: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)
    iframes: list[str] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)
    forms: list[str] = field(default_factory=list)
    html_urls: list[str] = field(default_factory=list)
    network: list[tuple[str, str, str]] = field(default_factory=list)  # method, url, type
    json_hits: list[JsonHit] = field(default_factory=list)
    # XHR/fetch calls whose URL looks like a jobs API (body may not have been readable)
    job_api_calls: list[tuple[str, str, str | None]] = field(default_factory=list)
    text: str = ""
    blocked: str | None = None
    error: str | None = None
    skipped: str | None = None  # robots / forbidden host


async def _read_json(resp: Response, hits: list[JsonHit]) -> None:
    try:
        req = resp.request
        if req.resource_type not in ("xhr", "fetch"):
            return
        if IGNORED_NETWORK_HOSTS.search(urlsplit(resp.url).netloc):
            return
        if NON_JOB_URL.search(urlsplit(resp.url).path):
            return
        ctype = (await resp.all_headers()).get("content-type", "")
        if "json" not in ctype and "javascript" not in ctype and "text/plain" not in ctype:
            return
        body = await resp.body()
        if len(body) > MAX_JSON_BYTES:
            return
        data = json.loads(body)
    except (PWError, ValueError, UnicodeDecodeError):
        return
    found = find_job_list(data, url=resp.url)
    if not found:
        return
    path, items = found
    first = items[0] if items else {}
    sample = {
        k: (v if len(json.dumps(v, default=str)) < 400 else "<truncated>") for k, v in first.items()
    }
    hits.append(
        JsonHit(
            url=resp.url,
            method=req.method,
            post_data=(req.post_data or None) and req.post_data[:4000],
            status=resp.status,
            json_path=path,
            items=len(items),
            total=total_hint(data),
            sample_keys=sorted(first.keys())[:60],
            sample=sample,
        )
    )


def detect_block(obs: PageObs, has_password: bool) -> str | None:
    if BLOCK_TITLES.search(obs.title.strip()):
        return f"bot protection page (title: {obs.title.strip()[:60]!r}, HTTP {obs.status})"
    short = len(obs.text.strip()) < 300
    if any(CAPTCHA_HOSTS.search(u or "") for u in obs.iframes) and short:
        return "captcha challenge"
    if obs.status in (401, 403, 429) and short:
        return f"HTTP {obs.status} with no page content"
    path = (urlsplit(obs.final_url or "").path + " " + obs.title).lower()
    if has_password and re.search(r"log ?in|sign ?in|sso|auth", path) and short:
        return "login required"
    return None


async def visit(
    context: BrowserContext,
    client: PoliteClient,
    url: str,
    html_dir: Path | None = None,
    label: str = "page",
) -> PageObs:
    obs = PageObs(requested_url=url)
    if is_forbidden_host(url):
        obs.skipped = "forbidden job board (ToS)"
        return obs
    verdict = await client.robots.check(url)
    if not verdict.allowed:
        if "unreachable" in verdict.reason:
            # DNS / TLS / timeout: the host itself is down, not a robots refusal
            obs.error = (
                "host unreachable: "
                + verdict.reason.split("unreachable (", 1)[-1].split(") -> treated", 1)[0]
            )
        else:
            obs.skipped = f"robots.txt: {verdict.reason}"
        return obs

    page = await context.new_page()
    pending: list[asyncio.Task] = []

    def on_request(req) -> None:
        if len(obs.network) < 400:
            obs.network.append((req.method, req.url, req.resource_type))
        if (
            req.resource_type in ("xhr", "fetch")
            and JOB_API_PATH.search(urlsplit(req.url).path)
            and not IGNORED_NETWORK_HOSTS.search(urlsplit(req.url).netloc)
            and len(obs.job_api_calls) < 50
        ):
            obs.job_api_calls.append((req.method, req.url, (req.post_data or None)))

    def on_response(resp: Response) -> None:
        pending.append(asyncio.ensure_future(_read_json(resp, obs.json_hits)))

    page.on("request", on_request)
    page.on("response", on_response)
    try:
        await client.limiter.wait(url)
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        obs.status = resp.status if resp else None
        with contextlib.suppress(PWTimeout):
            await page.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
        try:  # trigger lazy-loaded job widgets
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await page.wait_for_timeout(1500)
            await page.wait_for_load_state("networkidle", timeout=5000)
        except (PWTimeout, PWError):
            pass
        if not obs.json_hits and not obs.job_api_calls:
            await _click_listing_control(page)
        obs.final_url = page.url
        data = await page.evaluate(PAGE_SCRIPT)
        for frame in page.frames[1:]:
            try:
                fd = await frame.evaluate(PAGE_SCRIPT)
            except PWError:
                continue
            data["links"] += fd["links"]
            data["iframes"] += fd["iframes"]
            data["scripts"] += fd["scripts"]
            data["forms"] += fd["forms"]
            obs.iframes.append(frame.url)
        obs.links = [(u, t) for u, t in data["links"] if u.startswith("http")][:1500]
        obs.iframes += [u for u in data["iframes"] if u]
        obs.scripts = [u for u in data["scripts"] if u]
        obs.forms = [u for u in data["forms"] if u]
        obs.text = data["text"]
        obs.title = data["title"]
        html = await page.content()
        obs.html_urls = sorted(set(URL_IN_HTML.findall(html)))[:3000]
        if html_dir:
            html_dir.mkdir(parents=True, exist_ok=True)
            (html_dir / f"{label}.html").write_text(html)
        obs.blocked = detect_block(obs, data["hasPassword"])
        if not obs.blocked and obs.status and obs.status >= 500:
            obs.error = f"HTTP {obs.status} ({obs.title.strip()[:80]!r} at {obs.final_url})"
        elif not obs.blocked and "maintenance" in (obs.final_url or "").lower():
            obs.error = f"site under maintenance ({obs.final_url})"
    except PWTimeout:
        obs.error = f"navigation timeout after {NAV_TIMEOUT_MS // 1000}s"
    except PWError as e:
        obs.error = str(e).splitlines()[0][:300]
    finally:
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await page.close()
    return obs


LISTING_CONTROL = re.compile(
    r"^\s*(open (jobs|positions|roles)|view (all )?(jobs|openings|positions|roles)|"
    r"see (all )?(jobs|openings|positions|roles)|current openings|all jobs|explore (all )?jobs|"
    r"search jobs|browse jobs|job openings)\s*$",
    re.I,
)


async def _click_listing_control(page) -> None:
    """Click one visible 'Open jobs'-style control (SPA job boards that load the list on click)."""
    try:
        loc = page.get_by_text(LISTING_CONTROL)
        n = min(await loc.count(), 5)
        for i in range(n):
            el = loc.nth(i)
            if not await el.is_visible():
                continue
            href = await el.evaluate("e => (e.closest('a') || {}).href || ''")
            if href and (
                is_forbidden_host(href) or urlsplit(href).netloc != urlsplit(page.url).netloc
            ):
                continue  # only same-host in-app navigation
            await el.click(timeout=5000)
            with contextlib.suppress(PWTimeout):
                await page.wait_for_load_state("networkidle", timeout=10_000)
            await page.wait_for_timeout(1500)
            return
    except (PWTimeout, PWError):
        return


CAREERS_TEXT = re.compile(
    r"\b(careers?|jobs?|open (positions|roles)|current openings|openings|join (us|our team)|"
    r"work with us|vacanc(y|ies)|we'?re hiring|hiring|life at)\b",
    re.I,
)
CAREERS_HREF = re.compile(
    r"/(careers?|jobs?|join-?us|openings|work-with-us|vacancies|opportunities|life-at)\b", re.I
)
SKIP_HREF = re.compile(r"^(mailto:|tel:|javascript:)|\.(pdf|jpg|png|zip|docx?)$", re.I)


def careers_links(obs: PageObs, site_url: str) -> list[str]:
    """Same-site links that look like a careers/jobs page, best first."""
    site = rate_key(site_url)
    scored: dict[str, int] = {}
    for href, text in obs.links:
        if SKIP_HREF.search(href) or is_forbidden_host(href):
            continue
        if rate_key(href) != site:
            continue
        clean = href.split("#")[0]
        if clean.rstrip("/") == (obs.final_url or "").split("#")[0].rstrip("/"):
            continue
        score = 0
        if CAREERS_TEXT.search(text):
            score += 3
        if CAREERS_HREF.search(urlsplit(clean).path):
            score += 2
        if score:
            scored[clean] = max(scored.get(clean, 0), score)
    return [u for u, _ in sorted(scored.items(), key=lambda kv: -kv[1])]


def listing_links(obs: PageObs) -> list[str]:
    """Same-host links labelled like 'Open Jobs' / 'View all openings' (the full job list)."""
    host = urlsplit(obs.final_url or "").netloc
    out = []
    for href, text in obs.links:
        if urlsplit(href).netloc == host and LISTING_CONTROL.match(text or ""):
            clean = href.split("#")[0]
            if clean.rstrip("/") != (obs.final_url or "").rstrip("/") and clean not in out:
                out.append(clean)
    return out


JOB_LINK = re.compile(
    r"/(jobs?|careers?|openings?|positions?|vacanc(y|ies)|requisitions?|job-details?|"
    r"jobdetails?|opportunit(y|ies))/[^/?#]{3,}|[?&](job_?id|jobid|req_?id|gh_jid|id)=",
    re.I,
)


def html_job_links(obs: PageObs) -> list[str]:
    """Distinct links that look like individual job postings on this page."""
    out: set[str] = set()
    base = (obs.final_url or "").split("#")[0].rstrip("/")
    for href, _ in obs.links:
        h = href.split("#")[0].rstrip("/")
        if h == base or is_forbidden_host(h) or SKIP_HREF.search(h):
            continue
        if JOB_LINK.search(h):
            out.add(h)
    return sorted(out)
