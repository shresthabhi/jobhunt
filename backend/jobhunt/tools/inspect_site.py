"""Investigate where a company's jobs live, using the same polite crawler as everything else
(robots.txt, ~1 req/s per domain, cache, honest User-Agent; forbidden boards never fetched).

    uv run python -m jobhunt.tools.inspect_site fetch  <url>   # plain HTTP GET of a page
    uv run python -m jobhunt.tools.inspect_site render <url>   # real browser: links + job-like JSON calls
    uv run python -m jobhunt.tools.inspect_site json   <url> [--post '{"k":"v"}' | --form '{"k":"v"}']

Prints a compact report: status, final URL, ATS signals, JobPosting JSON-LD, job-looking links,
and (render) the XHR/fetch calls that returned job-like JSON with their request bodies.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from jobhunt.adapters.schema_org import job_posting
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed
from jobhunt.discovery.platforms import detect_signals, is_forbidden_host

JOBY = re.compile(r"/(jobs?|careers?|openings?|positions?|vacanc|requisition|apply)[/?#=-]", re.I)


def _short(o, depth=0):
    if isinstance(o, dict):
        return {
            k: _short(v, depth + 1) for k, v in list(o.items())[:40] if v not in (None, "", [], {})
        }
    if isinstance(o, list):
        return (
            ([_short(o[0], depth + 1), f"...{len(o)} items"] if len(o) > 1 else [_short(o[0])])
            if o
            else []
        )
    if isinstance(o, str):
        return o[:120]
    return o


def _signals(urls: list[str]) -> list[str]:
    seen = []
    for u in urls:
        for s in detect_signals(u, "page"):
            tag = f"{s.platform}" + (f" token={s.token}" if s.token else "") + f"  <- {u[:120]}"
            if s.platform not in {x.split()[0] for x in seen}:
                seen.append(tag)
    return seen


def _report_html(url: str, final: str, status: int, html: str) -> None:
    t = HTMLParser(html)
    title = t.css_first("title")
    links = [(a.attributes.get("href") or "", a.text(strip=True)[:60]) for a in t.css("a")]
    srcs = [n.attributes.get("src") or "" for n in t.css("script[src], iframe[src]")]
    print(f"status={status} final={final}")
    print(f"title={title.text(strip=True)[:100] if title else ''!r}  bytes={len(html)}")
    print("ATS signals:", _signals([h for h, _ in links] + srcs + [final]) or "none")
    print("JobPosting JSON-LD on this page:", bool(job_posting(html)))
    joby = [(h, x) for h, x in links if JOBY.search(h + "/")]
    print(f"job-looking links: {len(joby)}")
    for h, x in joby[:40]:
        print(f"   {h[:140]}  [{x}]")
    ifr = [n.attributes.get("src") for n in t.css("iframe[src]")]
    if ifr:
        print("iframes:", ifr[:5])
    body = t.body.text(separator=" ", strip=True) if t.body else ""
    print("page text:", re.sub(r"\s+", " ", body)[:3000])


async def fetch(url: str) -> None:
    async with PoliteClient() as c:
        try:
            r = await c.get_html(url)
        except RobotsDisallowed as e:
            print("ROBOTS DISALLOWED:", e)
            return
        _report_html(url, r.url, r.status_code, r.text)


async def get_json(url: str, post: dict | None, form: dict | None) -> None:
    async with PoliteClient() as c:
        try:
            if form is not None:
                r = await c.post(url, form=form)
            elif post is not None:
                r = await c.post(url, json_body=post)
            else:
                r = await c.get(url)
        except RobotsDisallowed as e:
            print("ROBOTS DISALLOWED:", e)
            return
        print(
            f"status={r.status_code} final={r.url} type={r.headers.get('content-type')} bytes={len(r.text)}"
        )
        try:
            print(json.dumps(_short(r.json()), indent=1, ensure_ascii=False)[:4000])
        except ValueError:
            print(r.text[:1500])


async def render(url: str) -> None:
    from playwright.async_api import async_playwright

    from jobhunt.discover import _browser_ua
    from jobhunt.discovery.browser import listing_links, visit
    from jobhunt.settings import get_settings

    async with PoliteClient() as c, async_playwright() as pw:
        browser = await pw.chromium.launch()
        ctx = await browser.new_context(
            user_agent=_browser_ua(browser, get_settings().user_agent),
            viewport={"width": 1366, "height": 900},
            locale="en-IN",
        )

        async def _route(route):
            req = route.request
            if req.resource_type in ("image", "media", "font") or is_forbidden_host(req.url):
                return await route.abort()
            return await route.continue_()

        await ctx.route("**/*", _route)
        obs = await visit(ctx, c, url, Path("/tmp/jobhunt-inspect"), "inspect")
        await browser.close()
    print(f"status={obs.status} final={obs.final_url} title={obs.title[:100]!r}")
    for k in ("blocked", "error", "skipped"):
        if getattr(obs, k):
            print(f"{k.upper()}: {getattr(obs, k)}")
    urls = [h for h, _ in obs.links] + obs.iframes + obs.scripts + [u for _, u, _ in obs.network]
    print("ATS signals:", _signals(urls) or "none")
    print("iframes:", obs.iframes[:5])
    print(f"job-like JSON responses: {len(obs.json_hits)}")
    for h in obs.json_hits[:8]:
        print(f"  {h.method} {h.url[:220]}")
        if h.post_data:
            print(f"     body: {h.post_data[:400]}")
        print(f"     at {h.json_path}: {h.items} items, total={h.total}, keys={h.sample_keys[:25]}")
    if obs.job_api_calls:
        print(
            "job-API-looking calls (body unread):",
            [f"{m} {u[:160]}" for m, u, _ in obs.job_api_calls[:8]],
        )
    ll = listing_links(obs)
    joby = [(h, x) for h, x in obs.links if JOBY.search(h + "/")]
    print(f"listing links: {ll[:8]}")
    print(f"job-looking links: {len(joby)}")
    for h, x in joby[:40]:
        print(f"   {h[:140]}  [{x[:60]}]")
    print("page text:", re.sub(r"\s+", " ", obs.text)[:3000])


def main() -> None:
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    cmd, url = sys.argv[1], sys.argv[2]
    if is_forbidden_host(url):
        print("FORBIDDEN BOARD (LinkedIn/Naukri/Indeed/Glassdoor): not fetched")
        return
    if cmd == "fetch":
        asyncio.run(fetch(url))
    elif cmd == "render":
        asyncio.run(render(url))
    elif cmd == "json":
        args = sys.argv[3:]
        post = json.loads(args[args.index("--post") + 1]) if "--post" in args else None
        form = json.loads(args[args.index("--form") + 1]) if "--form" in args else None
        asyncio.run(get_json(url, post, form))
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
