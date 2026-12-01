"""Phase 1 discovery: visit each company's careers site and tag its job platform.

    uv run python -m jobhunt.discover [--company NAME] [--limit N] [--refresh]
                                      [--status FAILED] [--concurrency 6] [--report-only]

Per-company results are cached in data/discovery/raw/{slug}.json (re-runs skip fresh ones),
captured job-like network calls go to data/discovery/network/{slug}.json, and the aggregate
goes to data/discovery/discovery_results.csv plus the `companies` table.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import csv
import json
import logging
import time
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Browser, async_playwright
from playwright.async_api import Error as PWError
from sqlalchemy import select

from jobhunt.crawl.polite import PoliteClient, rate_key
from jobhunt.db import SessionLocal
from jobhunt.discovery.browser import (
    PageObs,
    careers_links,
    html_job_links,
    listing_links,
    visit,
)
from jobhunt.discovery.platforms import (
    ADAPTER_TAG,
    NEEDS_NETWORK_CAPTURE,
    Signal,
    canonical_api_endpoint,
    detect_boards,
    detect_signals,
    normalize_csv_platform,
    rank_platforms,
)
from jobhunt.discovery.probes import ProbeResult, probe_platform, test_endpoint
from jobhunt.models import Company, RunError, ScrapeRun
from jobhunt.settings import browser_user_agent, get_settings
from jobhunt.util import utcnow

log = logging.getLogger("jobhunt.discover")

MAX_PAGES = 4
COMPANY_TIMEOUT_S = 300
FRESH_SECONDS = 7 * 24 * 3600
PROBEABLE = {"Greenhouse", "Lever", "Ashby", "Workable", "SmartRecruiters", "Workday"}

CSV_COLUMNS = [
    "company_name", "detected_platform", "board_token", "api_endpoint", "evidence",
    "adapter_tag", "status", "error", "checked_at",
    "jobs_reported", "start_url", "final_url", "csv_platform", "csv_board_token",
    "correction", "csv_api_test", "platform_probe", "json_endpoints_found",
    "external_boards", "other_platform_signals",
]  # fmt: skip


def _dirs() -> dict[str, Path]:
    base = get_settings().data_dir / "discovery"
    d = {
        "base": base,
        "raw": base / "raw",
        "network": base / "network",
        "pages": get_settings().data_dir / "cache" / "pages",
    }
    for p in d.values():
        p.mkdir(parents=True, exist_ok=True)
    return d


def _with_scheme(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip()
    return url if url.startswith("http") else f"https://{url}"


def _collect_signals(obs: PageObs) -> list[Signal]:
    sigs: list[Signal] = []
    if obs.final_url:
        sigs += detect_signals(obs.final_url, "navigated")
    for _, url, rtype in obs.network:
        sigs += detect_signals(
            url, "network" if rtype in ("xhr", "fetch", "document") else "script"
        )
    for url in obs.iframes:
        sigs += detect_signals(url, "iframe")
    for url, _ in obs.links:
        sigs += detect_signals(url, "link")
    for url in obs.forms:
        sigs += detect_signals(url, "form")
    for url in obs.scripts:
        sigs += detect_signals(url, "script")
    for url in obs.html_urls:
        sigs += detect_signals(url, "html")
    return sigs


def _ats_link(obs: PageObs, platform: str) -> str | None:
    """A link/iframe on the page pointing at the platform's hosted job board."""
    for url in [*obs.iframes, *(u for u, _ in obs.links)]:
        if any(s.platform == platform for s in detect_signals(url, "link")):
            return url
    return None


async def _csv_checks(client: PoliteClient, c: Company) -> ProbeResult | None:
    """Test the CSV's API endpoint, or the canonical endpoint for its platform+token."""
    if c.csv_api_endpoint:
        row = _CSV_ROWS.get(c.name, {})
        return await test_endpoint(
            client, c.csv_api_endpoint, row.get("http_method"), row.get("request_body")
        )
    plat = normalize_csv_platform(c.csv_platform)
    if plat in PROBEABLE and c.csv_board_token:
        token = c.csv_board_token
        if plat == "Workday":
            return None  # CSV Workday tokens lack the host; only usable via api_endpoint
        return await probe_platform(client, plat, token)
    return None


_CSV_ROWS: dict[str, dict] = {}


def _load_csv_rows(extra: str | None = None) -> None:
    for path in [get_settings().input_csv] + ([extra] if extra else []):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                _CSV_ROWS[row["company_name"].strip()] = row


async def discover_company(browser: Browser, client: PoliteClient, c: Company) -> dict:
    d = _dirs()
    s = get_settings()
    result: dict = {
        "company_name": c.name,
        "slug": c.slug,
        "detected_platform": None,
        "board_token": None,
        "api_endpoint": None,
        "evidence": None,
        "adapter_tag": None,
        "status": None,
        "error": None,
        "jobs_reported": None,
        "start_url": None,
        "final_url": None,
        "csv_platform": c.csv_platform,
        "csv_board_token": c.csv_board_token,
        "correction": None,
        "csv_api_test": None,
        "platform_probe": None,
        "json_endpoints_found": 0,
        "external_boards": None,
        "other_platform_signals": None,
        "pages": [],
    }

    csv_task = asyncio.ensure_future(_csv_checks(client, c))

    careers = _with_scheme(c.careers_url)
    home = _with_scheme(c.website)
    start = careers or home
    result["start_url"] = start

    visits: list[PageObs] = []
    signals: list[Signal] = []
    found_careers_page = bool(careers)

    if start:
        context = await browser.new_context(
            user_agent=_browser_ua(browser, s.user_agent),
            viewport={"width": 1366, "height": 900},
            locale="en-IN",
        )

        async def _route(route):
            req = route.request
            if req.resource_type in ("image", "media", "font"):
                return await route.abort()
            from jobhunt.discovery.platforms import is_forbidden_host

            if is_forbidden_host(req.url) and req.resource_type != "document":
                return await route.abort()
            return await route.continue_()

        await context.route("**/*", _route)
        try:
            queue: list[tuple[str, str]] = [(start, "start")]
            seen: set[str] = set()
            while queue and len(visits) < MAX_PAGES:
                url, why = queue.pop(0)
                key = url.split("#")[0].rstrip("/")
                if key in seen:
                    continue
                seen.add(key)
                obs = await visit(context, client, url, d["pages"] / c.slug, f"p{len(visits)}")
                visits.append(obs)
                result["pages"].append(
                    {
                        "url": url,
                        "why": why,
                        "final_url": obs.final_url,
                        "status": obs.status,
                        "title": obs.title[:120],
                        "error": obs.error,
                        "blocked": obs.blocked,
                        "skipped": obs.skipped,
                        "json_hits": len(obs.json_hits),
                        "job_api_calls": obs.job_api_calls[:10],
                        "job_links": len(html_job_links(obs)),
                    }
                )
                new_sigs = _collect_signals(obs)
                signals += new_sigs
                if (obs.error or "unreachable" in (obs.skipped or "")) and why == "start":
                    host = urlsplit(url).netloc
                    if not host.startswith("www.") and host.count(".") == 1:
                        queue.insert(0, (url.replace(host, "www." + host, 1), "www variant"))
                        continue
                if obs.error or obs.skipped or obs.blocked:
                    # careers_url broken -> fall back to homepage and look for a careers link
                    if why == "start" and careers and home and rate_key(home) and home != start:
                        found_careers_page = False
                        queue.append((home, "homepage fallback"))
                    continue
                if (
                    why in ("careers link", "homepage fallback") or (why == "start" and not careers)
                ) and CAREERS_PATH_HINT(obs):
                    found_careers_page = True
                ranked = rank_platforms(signals)
                top = ranked[0] if ranked else None
                have_json = any(v.json_hits for v in visits)
                have_api = have_json or (top and _platform_api_call(visits, top.platform))
                if top and top.platform in NEEDS_NETWORK_CAPTURE and not have_api:
                    nxt = [u for u in listing_links(obs) if u.rstrip("/") not in seen]
                    if nxt:
                        queue.insert(0, (nxt[0], "job list link"))
                        continue
                # Follow the hosted ATS board when we still need its network calls/token.
                if top and (
                    (top.platform in NEEDS_NETWORK_CAPTURE and not have_json) or not top.token
                ):
                    ats = _ats_link(obs, top.platform)
                    if ats and ats.split("#")[0].rstrip("/") not in seen:
                        queue.insert(0, (ats, f"{top.platform} board link"))
                        continue
                if not top and not have_json and len(html_job_links(obs)) < 3:
                    for link in careers_links(obs, obs.final_url or url)[:2]:
                        queue.append((link, "careers link"))
        finally:
            await context.close()

    csv_probe: ProbeResult | None = await csv_task
    if csv_probe:
        result["csv_api_test"] = f"{'OK' if csv_probe.ok else 'FAIL'}: {csv_probe.detail}"

    _decide(result, c, visits, signals, csv_probe, found_careers_page)

    # Probe the detected platform's public API to confirm the token.
    plat, token = result["detected_platform"], result["board_token"]
    if plat in PROBEABLE and token and result["status"] == "OK":
        probe = await probe_platform(client, plat, token)
        if probe:
            result["platform_probe"] = f"{'OK' if probe.ok else 'FAIL'}: {probe.detail}"
            if probe.ok:
                result["jobs_reported"] = probe.job_count
            elif probe.robots_blocked:
                result["status"] = "BLOCKED"
                result["error"] = f"{plat} API disallowed by robots.txt ({probe.url})"
            else:
                result["status"] = "FAILED"
                if "maintenance" in probe.detail:
                    result["error"] = f"{plat} temporarily unavailable: {probe.detail}"
                else:
                    result["error"] = f"{plat} token '{token}' failed API check: {probe.detail}"

    # Network capture file for adapter building (Phase 2).
    hits = [dict(asdict(h), page=v.final_url) for v in visits for h in v.json_hits]
    result["json_endpoints_found"] = len(hits)
    net_file = d["network"] / f"{c.slug}.json"
    api_calls = [list(call) for v in visits for call in v.job_api_calls]
    if hits or api_calls:
        net_file.write_text(
            json.dumps({"json_hits": hits, "job_api_calls": api_calls}, indent=1, default=str)
        )
    else:
        net_file.unlink(missing_ok=True)  # drop stale capture from an earlier run

    result["correction"] = _correction(c, result)
    result["final_url"] = next((v.final_url for v in reversed(visits) if v.final_url), None)
    result["checked_at"] = utcnow().isoformat(timespec="seconds")
    return result


def CAREERS_PATH_HINT(obs: PageObs) -> bool:  # noqa: N802
    hay = f"{urlsplit(obs.final_url or '').path} {obs.title}".lower()
    return any(w in hay for w in ("career", "job", "join", "opening", "hiring", "vacanc", "work"))


def _browser_ua(browser: Browser, ua_suffix: str = "") -> str:
    return browser_user_agent(browser.version)


def _best_json_hit(visits: list[PageObs]):
    hits = [h for v in visits for h in v.json_hits]
    if not hits:
        return None
    from jobhunt.discovery.jobjson import _looks_like_job

    # prefer responses whose items carry job-specific keys, then size
    return max(hits, key=lambda h: (_looks_like_job(h.sample), h.total or 0, h.items))


def _platform_api_call(visits: list[PageObs], platform: str):
    """A jobs-API-looking XHR made to the platform's own host."""
    for v in visits:
        for call in v.job_api_calls:
            if any(s.platform == platform for s in detect_signals(call[1], "network")):
                return call
    return None


def _decide(result, c, visits, signals, csv_probe, found_careers_page) -> None:
    ranked = rank_platforms(signals)
    others = [f"{r.platform}({r.token or '-'};score={r.score})" for r in ranked[1:6]]
    result["other_platform_signals"] = "; ".join(others) or None
    all_urls = [u for v in visits for u, _ in v.links] + [u for v in visits for u in v.iframes]
    boards = detect_boards(all_urls)
    result["external_boards"] = "; ".join(f"{k}: {u}" for k, u in boards.items()) or None
    best_hit = _best_json_hit(visits)
    job_links = sorted({u for v in visits for u in html_job_links(v)})
    loaded = [v for v in visits if v.final_url and not v.error and not v.blocked]
    robots = next((v for v in visits if (v.skipped or "").startswith("robots")), None)
    bot_wall = next((v for v in visits if v.blocked), None)

    def set_(platform, token, endpoint, evidence, status, error=None):
        result.update(
            detected_platform=platform,
            board_token=token,
            api_endpoint=endpoint,
            evidence=evidence,
            adapter_tag=ADAPTER_TAG.get(platform) if platform else None,
            status=status,
            error=error,
        )

    if ranked:
        top = ranked[0]
        ev = top.best_evidence
        evidence = f"{ev.source}: {ev.url}" if ev else None
        hit_on_platform = best_hit and any(
            s.platform == top.platform for s in detect_signals(best_hit.url, "network")
        )
        if top.platform in PROBEABLE:
            if top.token:
                endpoint = canonical_api_endpoint(top.platform, top.token)
                set_(top.platform, top.token, endpoint, evidence, "OK")
            else:
                msg = f"{top.platform} detected but board token not in any observed URL"
                set_(top.platform, None, None, evidence, "FAILED", msg)
        elif best_hit and (hit_on_platform or top.platform in NEEDS_NETWORK_CAPTURE):
            set_(top.platform, top.token, best_hit.url,
                 f"{evidence} | network JSON: {best_hit.method} {best_hit.url}", "OK")  # fmt: skip
            result["jobs_reported"] = best_hit.total if best_hit.total is not None else None
        elif api_call := _platform_api_call(visits, top.platform):
            method, url, _ = api_call
            set_(top.platform, top.token, url,
                 f"{evidence} | network XHR (body not captured): {method} {url}", "OK")  # fmt: skip
        else:
            set_(top.platform, top.token, None, evidence, "NEEDS_BROWSER",
                 "platform detected but its jobs JSON endpoint was not captured")  # fmt: skip
        return

    if best_hit:
        set_("Custom (JSON API)", None, best_hit.url,
             f"network JSON: {best_hit.method} {best_hit.url} ({best_hit.items} items at "
             f"{best_hit.json_path})", "OK")  # fmt: skip
        result["jobs_reported"] = best_hit.total
        return

    if csv_probe and csv_probe.ok:
        plat = normalize_csv_platform(c.csv_platform) or "Custom (JSON API)"
        if plat == "Custom":
            plat = "Custom (JSON API)"
        token = c.csv_board_token if plat in PROBEABLE else None
        set_(plat, token, csv_probe.url,
             f"csv_api_tested: {csv_probe.url} ({csv_probe.detail}); not seen on live site",
             "OK")  # fmt: skip
        result["jobs_reported"] = csv_probe.job_count
        return

    if len(job_links) >= 3:
        set_("Custom (HTML)", None, None,
             f"{len(job_links)} job-like links, e.g. {job_links[0]}", "NEEDS_BROWSER")  # fmt: skip
        return

    if boards:
        set_(None, None, None, result["external_boards"], "EXTERNAL_BOARD_ONLY",
             "no own job board found; links only to external job boards")  # fmt: skip
        result["adapter_tag"] = None
        return

    if robots and (not loaded or robots.requested_url == result["start_url"]):
        set_(None, None, None, robots.requested_url, "BLOCKED", robots.skipped)
        return
    if bot_wall:
        set_(None, None, None, bot_wall.final_url, "BLOCKED", bot_wall.blocked)
        return

    if not result["start_url"]:
        set_(None, None, None, None, "NO_CAREERS_PAGE", "no careers URL or website in input")
        return
    if not loaded:
        errs = "; ".join(f"{v.requested_url}: {v.error or v.skipped}" for v in visits)
        set_(None, None, None, None, "FAILED", f"could not load any page ({errs})"[:1000])
        return
    broken = [v for v in visits if v.error and v is not visits[0]]
    if not found_careers_page and broken:
        errs = "; ".join(f"{v.requested_url}: {v.error}" for v in broken)
        set_(None, None, None, None, "FAILED", f"careers page link failed to load ({errs})"[:1000])
        return
    if not found_careers_page:
        set_(None, None, None, loaded[0].final_url, "NO_CAREERS_PAGE",
             "homepage loaded but no careers/jobs link found")  # fmt: skip
        return
    set_(None, None, None, loaded[-1].final_url, "FAILED",
         "NO_JOB_LISTINGS: careers page loaded but no ATS, job API or job links found "
         "(may list no openings, or only accept email applications)")  # fmt: skip


def _correction(c: Company, r: dict) -> str | None:
    csv_plat = normalize_csv_platform(c.csv_platform)
    live = r["detected_platform"]
    if not live:
        return None
    parts = []
    live_cmp = "Custom" if live.startswith("Custom") else live
    if (csv_plat or "") != live_cmp:
        parts.append(f"platform: CSV={c.csv_platform or 'empty'} -> live={live}")
    if r["board_token"] and c.csv_board_token and c.csv_board_token not in r["board_token"]:
        parts.append(f"token: CSV={c.csv_board_token} -> live={r['board_token']}")
    return "; ".join(parts) or None


# ---------------------------------------------------------------------------------------------


def _select(args) -> list[Company]:
    with SessionLocal() as s:
        q = select(Company).order_by(Company.name)
        companies = list(s.scalars(q))
    if getattr(args, "input_csv", None):
        with open(args.input_csv, encoding="utf-8-sig", newline="") as f:
            wanted = {r["company_name"].strip() for r in csv.DictReader(f)}
        companies = [c for c in companies if c.name in wanted]
    if args.company:
        needles = [n.lower() for n in args.company]
        companies = [c for c in companies if any(n in c.name.lower() for n in needles)]
    if args.status:
        raw = _dirs()["raw"]
        keep = []
        for c in companies:
            p = raw / f"{c.slug}.json"
            if p.exists() and json.loads(p.read_text()).get("status") in args.status:
                keep.append(c)
        companies = keep
    if args.limit:
        companies = companies[: args.limit]
    return companies


async def run(args) -> None:
    d = _dirs()
    _load_csv_rows(getattr(args, "input_csv", None))
    companies = _select(args)
    todo = []
    for c in companies:
        p = d["raw"] / f"{c.slug}.json"
        fresh = p.exists() and time.time() - p.stat().st_mtime < FRESH_SECONDS
        if args.refresh or args.status or not fresh:
            todo.append(c)
    log.info("%d companies selected, %d to visit", len(companies), len(todo))

    if todo and not args.report_only:
        sem = asyncio.Semaphore(args.concurrency)
        done = 0
        async with PoliteClient(cache_ttl_seconds=6 * 3600) as client, async_playwright() as pw:
            browser = await pw.chromium.launch()
            relaunch = asyncio.Lock()
            uses = 0
            RECYCLE_EVERY = 40  # Chromium leaks memory over hundreds of contexts

            async def live_browser(force: bool = False) -> Browser:
                nonlocal browser, uses
                async with relaunch:
                    uses += 1
                    if force or not browser.is_connected() or uses % RECYCLE_EVERY == 0:
                        old = browser
                        browser = await pw.chromium.launch()
                        log.info("launched fresh browser (force=%s, uses=%d)", force, uses)
                        # let in-flight companies finish on the old one, then close it
                        asyncio.get_running_loop().call_later(
                            COMPANY_TIMEOUT_S + 10, lambda: asyncio.ensure_future(_safe_close(old))
                        )
                return browser

            async def one(c: Company) -> None:
                nonlocal done
                async with sem:
                    t0 = time.monotonic()
                    res = None
                    for attempt in (1, 2):
                        try:
                            res = await asyncio.wait_for(
                                discover_company(await live_browser(force=attempt == 2), client, c),
                                COMPANY_TIMEOUT_S,
                            )
                            break
                        except TimeoutError:
                            res = _error_result(
                                c, f"discovery timed out after {COMPANY_TIMEOUT_S}s"
                            )
                            break
                        except PWError as e:
                            if "has been closed" in str(e) and attempt == 1:
                                log.warning("browser died during %s; retrying once", c.name)
                                continue
                            res = _error_result(c, f"browser error: {str(e).splitlines()[0]}")
                            break
                        except Exception as e:  # noqa: BLE001 - never lose a company to a crash
                            log.exception("discovery crashed for %s", c.name)
                            res = _error_result(c, f"{type(e).__name__}: {e}")
                            break
                    (d["raw"] / f"{c.slug}.json").write_text(json.dumps(res, indent=1))
                    done += 1
                    log.info(
                        "[%d/%d] %-40s %-20s %-22s %s (%.0fs)",
                        done, len(todo), c.name[:40], res.get("status"),
                        (res.get("detected_platform") or "-")[:22],
                        (res.get("error") or res.get("board_token") or "")[:70],
                        time.monotonic() - t0,
                    )  # fmt: skip

            await asyncio.gather(*(one(c) for c in todo))
            await browser.close()

    write_outputs(
        companies,
        trigger="cli",
        scope=",".join(args.company or []) or args.input_csv or None,
        only_selected=bool(args.only_selected or args.input_csv),
    )


def _error_result(c: Company, error: str) -> dict:
    res = {k: None for k in CSV_COLUMNS}
    res.update(
        company_name=c.name,
        slug=c.slug,
        start_url=_with_scheme(c.careers_url or c.website),
        status="FAILED",
        error=error,
        csv_platform=c.csv_platform,
        csv_board_token=c.csv_board_token,
        checked_at=utcnow().isoformat(timespec="seconds"),
        pages=[],
    )
    return res


async def _safe_close(browser: Browser) -> None:
    with contextlib.suppress(Exception):
        await browser.close()


def write_outputs(
    companies: list[Company], trigger: str, scope: str | None, only_selected: bool = False
) -> None:
    """Aggregate every raw result into the CSV + companies table, and log a run.

    only_selected: update the companies table for the selected companies only, so statuses
    set by hand-triage for everyone else are left alone (discovery_results.csv is still
    rebuilt from every raw result)."""
    d = _dirs()
    raw_files = {p.stem: p for p in d["raw"].glob("*.json")}
    now = utcnow()
    rows: list[dict] = []
    with SessionLocal() as s:
        run = ScrapeRun(kind="discover", trigger=trigger, scope=scope, started_at=now)
        s.add(run)
        s.flush()
        by_slug = {c.slug: c for c in s.scalars(select(Company))}
        selected = {c.slug for c in companies}
        for slug, c in sorted(by_slug.items(), key=lambda kv: kv[1].name.lower()):
            p = raw_files.get(slug)
            if not p:
                continue
            r = json.loads(p.read_text())
            rows.append({k: r.get(k) for k in CSV_COLUMNS})
            if only_selected and slug not in selected:
                continue
            c.detected_platform = r.get("detected_platform")
            c.board_token = r.get("board_token")
            c.api_endpoint = r.get("api_endpoint")
            c.evidence = r.get("evidence")
            c.adapter_tag = r.get("adapter_tag")
            c.status = r.get("status")
            c.error = r.get("error")
            c.correction = r.get("correction")
            c.checked_at = _parse_dt(r.get("checked_at"))
            if slug in selected:
                run.companies_attempted += 1
                if r.get("status") in ("OK", "NEEDS_BROWSER"):
                    run.companies_ok += 1
                else:
                    run.companies_failed += 1
                    s.add(
                        RunError(
                            run=run,
                            company_name=c.name,
                            url=r.get("final_url") or r.get("start_url"),
                            error=f"{r.get('status')}: {r.get('error')}",
                            created_at=now,
                        )
                    )
        run.finished_at = utcnow()
        run.status = "done"
        s.commit()

    out = d["base"] / "discovery_results.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    log.info("wrote %s (%d rows)", out, len(rows))


def _parse_dt(v):
    from datetime import datetime

    return datetime.fromisoformat(v) if v else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--company", action="append", help="substring match; repeatable")
    ap.add_argument("--status", action="append", help="re-run only companies with this status")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--refresh", action="store_true", help="ignore cached per-company results")
    ap.add_argument("--report-only", action="store_true", help="only rebuild CSV/DB from cache")
    ap.add_argument(
        "--input-csv",
        help="only companies named in this CSV (implies --only-selected; its rows feed CSV checks)",
    )
    ap.add_argument(
        "--only-selected",
        action="store_true",
        help="write results to the DB for the selected companies only (keeps hand-set statuses)",
    )
    args = ap.parse_args()
    log_path = _dirs()["base"] / "discovery.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_path)],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
