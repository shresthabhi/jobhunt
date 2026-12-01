"""Import Darwinbox jobs from a capture the user saved in their own browser.

    uv run python -m jobhunt.manual_import --company "Tata 1mg" ~/Downloads/1mg.har [more files]

Darwinbox's job API answers this tool with a Cloudflare 403. When the careers page opens normally
in the user's own browser (signed out, no captcha solved on our behalf), the user can save what
their browser received and this command reads it. Nothing is fetched from the network here.

Accepted files:
  * a HAR export from the browser's Network tab ("Save all as HAR"). Only the response bodies of
    /ms/candidateapi/job/alljobs (list pages) and /ms/candidateapi/job/{id} (job details) on the
    company's own Darwinbox host are read. Request headers and cookies in the HAR are ignored and
    the HAR itself is not copied anywhere.
  * a single saved JSON response body: a list page ({"data": [...]}) or a job detail
    ({"message": {"job": {...}}}).

Jobs are normalized by the regular Darwinbox adapter, so field rules are identical to a live
scrape (a value missing from the capture stays null). Each job's source_platform reads
"Darwinbox (manual import)". The capture date goes in the company note and the run's scope: the
HAR's own request timestamp, or, for a bare JSON file, its modification date (the note says which).

Jobs that are absent from an import are only marked closed when the capture provably holds the
whole list: list pages 1..n are all present and page n is short (fewer items than the page size
the request asked for). Otherwise the import is partial and nothing is closed.

The company's status/error stay what the live scrape found (e.g. BLOCKED): the import adds jobs,
it doesn't make the site scrapable. The run is recorded as scrape_runs.kind = "import".
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select

from jobhunt.adapters.base import CompanyRef, RawJob, finalize_job
from jobhunt.adapters.darwinbox import DarwinboxAdapter, _company_id
from jobhunt.adapters.runner import company_ref
from jobhunt.db import SessionLocal
from jobhunt.models import Company, RunError, ScrapeRun
from jobhunt.storage import persist_company
from jobhunt.util import utcnow

log = logging.getLogger("jobhunt.manual_import")

LABEL = "Darwinbox (manual import)"  # fixed, so a re-import doesn't rewrite every job
_LIST_RX = re.compile(r"/ms/candidateapi/job/alljobs$")
_DETAIL_RX = re.compile(r"/ms/candidateapi/job/([A-Za-z0-9]+)$")


class ImportError_(Exception):  # noqa: N801 - avoid shadowing the builtin ImportError
    pass


@dataclass
class Capture:
    pages: dict[int, list[dict]] = field(default_factory=dict)  # page number -> items
    page_limits: dict[int, int] = field(default_factory=dict)  # page number -> requested limit
    unnumbered: list[dict] = field(default_factory=list)  # list items whose page is unknown
    details: dict[str, dict] = field(default_factory=dict)  # job id -> detail
    captured: list[date] = field(default_factory=list)
    date_source: set[str] = field(default_factory=set)  # "HAR request time" / "file modified"
    skipped_other_host: int = 0
    files: list[str] = field(default_factory=list)

    def items(self) -> list[dict]:
        out = [it for n in sorted(self.pages) for it in self.pages[n]] + self.unnumbered
        seen, uniq = set(), []
        for it in out:
            if (jid := it.get("id")) and jid not in seen:
                seen.add(jid)
                uniq.append(it)
        return uniq

    def complete(self) -> bool:
        """True only if pages 1..n are all present and the last one is short."""
        if self.unnumbered or not self.pages:
            return False
        n = max(self.pages)
        if sorted(self.pages) != list(range(1, n + 1)) or n not in self.page_limits:
            return False
        return len(self.pages[n]) < self.page_limits[n]


def _body_text(content: dict) -> str | None:
    text = content.get("text")
    if text is None:
        return None
    if content.get("encoding") == "base64":
        return base64.b64decode(text).decode("utf-8", "replace")
    return text


def _add_list(cap: Capture, payload, post_data: str | None) -> bool:
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return False
    req = {}
    if post_data:
        try:
            req = json.loads(post_data) or {}
        except ValueError:
            req = {}
    page = req.get("page")
    if isinstance(page, int):
        cap.pages[page] = [it for it in items if isinstance(it, dict)]
        if isinstance(req.get("limit"), int):
            cap.page_limits[page] = req["limit"]
    else:
        cap.unnumbered += [it for it in items if isinstance(it, dict)]
    return True


def _add_detail(cap: Capture, payload) -> bool:
    job = ((payload.get("message") or {}) if isinstance(payload, dict) else {}).get("job")
    if not isinstance(job, dict) or not job.get("id"):
        return False
    cap.details[str(job["id"])] = job
    return True


def read_har(path: Path, host: str, cap: Capture) -> None:
    har = json.loads(path.read_text())
    entries = (har.get("log") or {}).get("entries") or []
    used = 0
    for e in entries:
        req, resp = e.get("request") or {}, e.get("response") or {}
        parts = urlsplit(req.get("url") or "")
        if not (_LIST_RX.search(parts.path) or _DETAIL_RX.search(parts.path)):
            continue
        if parts.hostname != host:
            cap.skipped_other_host += 1
            continue
        if resp.get("status") != 200:
            continue
        text = _body_text(resp.get("content") or {})
        if not text:
            continue  # browser didn't keep the body (e.g. HAR saved without content)
        try:
            payload = json.loads(text)
        except ValueError:
            continue
        if _LIST_RX.search(parts.path):
            ok = _add_list(cap, payload, (req.get("postData") or {}).get("text"))
        else:
            ok = _add_detail(cap, payload)
        if ok:
            used += 1
            if started := e.get("startedDateTime"):
                cap.captured.append(datetime.fromisoformat(started.replace("Z", "+00:00")).date())
                cap.date_source.add("HAR request time")
    if used:
        cap.files.append(path.name)


def read_json(path: Path, cap: Capture) -> None:
    payload = json.loads(path.read_text())
    if _add_list(cap, payload, None) or _add_detail(cap, payload):
        cap.files.append(path.name)
        cap.captured.append(datetime.fromtimestamp(path.stat().st_mtime, UTC).date())
        cap.date_source.add("file modified")


def load_capture(paths: list[Path], ref: CompanyRef) -> Capture:
    host = ref.board_token
    cap = Capture()
    for p in paths:
        try:
            data = json.loads(p.read_text())
        except (OSError, ValueError) as e:
            raise ImportError_(f"{p}: not readable JSON/HAR ({e})") from e
        if isinstance(data, dict) and isinstance(data.get("log"), dict):
            read_har(p, host, cap)
        else:
            read_json(p, cap)
    if not cap.items():
        raise ImportError_(
            f"no Darwinbox job list responses for {host} in {', '.join(p.name for p in paths)}"
            + (f" ({cap.skipped_other_host} responses were for other hosts)"
               if cap.skipped_other_host else "")
        )  # fmt: skip
    return cap


def build_jobs(cap: Capture, ref: CompanyRef):
    adapter = DarwinboxAdapter()
    cid = _company_id(ref)
    raws, jobs = [], []
    for it in cap.items():
        jid = str(it["id"])
        raw = RawJob(
            source_id=jid,
            source_url=f"https://{ref.board_token}/ms/candidatev2/{cid}/careers/jobDetails/{jid}",
            listing=it,
            detail=cap.details.get(jid),
        )
        job = adapter.normalize(raw, ref)
        job.source_platform = LABEL
        raws.append(raw)
        jobs.append(finalize_job(job))
    return raws, jobs


def run(company_name: str, paths: list[Path]) -> dict:
    with SessionLocal() as s:
        c = s.scalar(select(Company).where(Company.name == company_name))
        if c is None:
            raise ImportError_(f"no company named {company_name!r} (exact name required)")
        ref = company_ref(c)
        if ref.platform != "Darwinbox" or not ref.board_token:
            raise ImportError_(
                f"{company_name} is not a Darwinbox company (platform {ref.platform})"
            )
        run_row = ScrapeRun(kind="import", trigger="cli", scope=company_name, started_at=utcnow())
        s.add(run_row)
        s.commit()
        run_id, company_id = run_row.id, c.id
    try:
        cap = load_capture(paths, ref)
        raws, jobs = build_jobs(cap, ref)
        complete = cap.complete()
        res = persist_company(company_id, ref, jobs, raws, run_id, complete)
    except Exception as e:
        with SessionLocal() as s:
            r = s.get(ScrapeRun, run_id)
            r.status, r.finished_at = "failed", utcnow()
            r.companies_attempted, r.companies_failed = 1, 1
            s.add(RunError(run=r, company_name=company_name, url=", ".join(map(str, paths)),
                           error=f"manual import: {type(e).__name__}: {e}"[:1000],
                           created_at=utcnow()))  # fmt: skip
            s.commit()
        raise
    day = max(cap.captured).isoformat() if cap.captured else "unknown date"
    pages = f"pages {sorted(cap.pages)}" if cap.pages else "list pages unnumbered"
    note = (
        f"manual import {utcnow().date()}: {len(jobs) - res.duplicates} jobs from "
        f"{', '.join(cap.files)} (captured {day}, by {' / '.join(sorted(cap.date_source))}); "
        f"{pages}, {len(cap.details)} job details; "
        + ("complete list, missing jobs closed" if complete
           else "partial capture, no jobs closed")
    )  # fmt: skip
    with SessionLocal() as s:
        r = s.get(ScrapeRun, run_id)
        r.companies_attempted, r.companies_ok = 1, 1
        r.jobs_seen, r.jobs_new = len(jobs) - res.duplicates, res.new
        r.jobs_updated, r.jobs_closed = res.updated, res.closed
        r.status, r.finished_at = "done", utcnow()
        r.scope = f"{company_name} (captured {day})"[:255]
        c = s.get(Company, company_id)
        c.last_note = note  # status/error stay the live scrape's verdict
        s.commit()
    return {"run_id": run_id, "note": note, "new": res.new, "updated": res.updated,
            "unchanged": res.unchanged, "closed": res.closed, "complete": complete}  # fmt: skip


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--company", required=True, help="exact company name")
    p.add_argument("files", nargs="+", type=Path, help=".har export(s) or saved JSON responses")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        out = run(args.company, args.files)
    except ImportError_ as e:
        log.error("%s: %s", args.company, e)
        sys.exit(1)
    log.info("run %d: %s", out["run_id"], out["note"])
    log.info("new %d, updated %d, unchanged %d, closed %d",
             out["new"], out["updated"], out["unchanged"], out["closed"])  # fmt: skip


if __name__ == "__main__":
    main()
