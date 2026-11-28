"""Run adapters for every company, store the jobs, and record coverage.

    uv run python -m jobhunt.scrape [--company NAME] [--adapter TAG] [--concurrency 8]

Per company: pick the adapter (registry order), fetch + normalize, download linked JD files,
upsert into the jobs table and data/jobs/{slug}/{job}/ (see storage.py), mark vanished jobs
inactive (only after a complete, successful fetch), log new jobs, update the companies table and
write data/discovery/adapter_coverage.csv and data/scrape/new_jobs/run_{id}.csv.

Coverage status: OK (adapter ran; 0 jobs is a valid result), BLOCKED (robots.txt / bot
protection), FAILED (other error, with reason), NO_ADAPTER (discovery status kept in the CSV).
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import signal
import sys
import time

from sqlalchemy import select

from jobhunt.adapters.base import finalize_job
from jobhunt.adapters.registry import adapter_for
from jobhunt.adapters.runner import company_ref
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed
from jobhunt.db import SessionLocal
from jobhunt.live import LiveProgress
from jobhunt.models import Company, NewJobEvent, RunError, ScrapeRun
from jobhunt.models import Job as JobRow
from jobhunt.settings import get_settings
from jobhunt.storage import job_folder, persist_company
from jobhunt.util import utcnow

log = logging.getLogger("jobhunt.scrape")
COMPANY_TIMEOUT_S = 3 * 3600  # big Workday boards at 3 s/request take a while

COVERAGE_COLUMNS = [
    "company_name", "sector", "discovery_status", "detected_platform", "adapter", "status",
    "jobs_returned", "last_success_at", "error", "note", "duration_s", "checked_at",
]  # fmt: skip


def _classify(exc: Exception) -> tuple[str, str]:
    msg = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, RobotsDisallowed):
        return "BLOCKED", f"robots.txt disallows {exc.url}"
    low = str(exc).lower()
    if any(k in low for k in ("cloudflare", "bot protection", "captcha", "http 403")):
        return "BLOCKED", msg
    return "FAILED", msg


_PERSIST_LOCK = asyncio.Lock()  # SQLite: one writer at a time


async def _download_attachments(client: PoliteClient, ref, jobs, raws) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for job, raw in zip(jobs, raws, strict=True):
        if not raw.attachments:
            continue
        folder = job_folder(ref.slug, job.job_id) / "attachments"
        entries = []
        for url in raw.attachments:
            try:
                path = await client.download(url, folder)
                entries.append({"url": url, "file": str(path.relative_to(get_settings().data_dir))})
            except Exception as e:  # noqa: BLE001 - record, never fail the job for an attachment
                entries.append(
                    {"url": url, "file": None, "error": f"{type(e).__name__}: {e}"[:300]}
                )
        out[job.job_id] = entries
    return out


async def run_company(
    client: PoliteClient, c: Company, run_id: int, live: LiveProgress | None = None
) -> dict:
    ref = company_ref(c)
    proto = adapter_for(ref)
    if live is not None:
        live.start(c.name, proto.name if proto else None, ref.platform)
    row = {
        "company_name": c.name,
        "company_id": c.id,
        "sector": c.sector,
        "detected_platform": ref.platform,
        "adapter": proto.name if proto else None,
        "checked_at": utcnow().isoformat(timespec="seconds"),
    }
    if proto is None:
        row.update(status="NO_ADAPTER", jobs_returned=None, error=c.error)
        return row
    adapter = type(proto)()  # fresh instance: per-company notes, no shared state
    t0 = time.monotonic()
    try:
        raws = await asyncio.wait_for(adapter.fetch_jobs(ref, client), COMPANY_TIMEOUT_S)
        progress.stage(f"normalizing {len(raws)} jobs")
        jobs = [finalize_job(adapter.normalize(r, ref)) for r in raws]
        if any(r.attachments for r in raws):
            progress.stage("downloading attachments")
        attachments = await _download_attachments(client, ref, jobs, raws)
        progress.stage("waiting for the database (another company is saving)")
        async with _PERSIST_LOCK:
            progress.stage(f"saving {len(jobs)} jobs and their files")
            res = await asyncio.to_thread(
                persist_company, c.id, ref, jobs, raws, run_id,
                not getattr(adapter, "partial", False), attachments,
            )  # fmt: skip
    except Exception as e:  # noqa: BLE001 - record every failure
        status, err = _classify(e)
        row.update(status=status, jobs_returned=None, error=err[:1000])
        log.warning("%s [%s] %s: %s", c.name, adapter.name, status, err[:200])
    else:
        row.update(
            status="OK",
            jobs_returned=len(jobs) - res.duplicates,
            error=None,
            last_success_at=row["checked_at"],
            new=res.new,
            updated=res.updated,
            unchanged=res.unchanged,
            closed=res.closed,
            reactivated=res.reactivated,
            closing_skipped=res.closing_skipped,
        )
    note = getattr(adapter, "last_note", None)
    if row.get("closing_skipped"):
        note = f"{note or ''}; closing skipped: {row['closing_skipped']}".lstrip("; ")
    row["note"] = note
    row["duration_s"] = round(time.monotonic() - t0, 1)
    return row


async def run(args) -> list[dict]:
    """Create the ScrapeRun row, scrape, save. A crash marks the run 'failed' (never left 'running')."""
    with SessionLocal() as s:
        companies = list(s.scalars(select(Company).order_by(Company.name)))
        scope = ",".join(args.company or args.adapter or []) or None
        run = ScrapeRun(kind="scrape", trigger=args.trigger, scope=scope, started_at=utcnow())
        s.add(run)
        s.commit()
        run_id = run.id
    try:
        return await _run(args, companies, run_id)
    except BaseException as e:
        with SessionLocal() as s:
            r = s.get(ScrapeRun, run_id)
            if r is not None and r.status == "running":
                r.status, r.finished_at = "failed", utcnow()
                s.add(RunError(run=r, company_name=None, url=None,
                               error=f"run aborted: {type(e).__name__}: {e}"[:1000],
                               created_at=utcnow()))  # fmt: skip
                s.commit()
        raise


async def _run(args, companies: list[Company], run_id: int) -> list[dict]:
    if getattr(args, "exact", False) and args.company:
        wanted = set(args.company)
        companies = [c for c in companies if c.name in wanted]
    elif args.company:
        needles = [n.lower() for n in args.company]
        companies = [c for c in companies if any(n in c.name.lower() for n in needles)]
    if args.adapter:
        companies = [
            c for c in companies if (a := adapter_for(company_ref(c))) and a.name in args.adapter
        ]
    live = LiveProgress(
        run_id,
        trigger=args.trigger,
        scope=",".join(args.company or args.adapter or []) or None,
        concurrency=args.concurrency,
        total=len(companies),
    )
    flusher = asyncio.create_task(live.run_flusher())
    try:
        rows = await _scrape_all(args, companies, run_id, live)
        live.phase("saving", "writing run totals, the new-jobs CSV and adapter_coverage.csv")
        await asyncio.to_thread(save, rows, run_id)
    except BaseException:
        live.stop("failed")
        flusher.cancel()
        raise
    live.stop("done")
    await flusher
    return rows


async def _scrape_all(
    args, companies: list[Company], run_id: int, live: LiveProgress
) -> list[dict]:
    live.phase("scraping", f"{len(companies)} companies, {args.concurrency} at a time")
    sem = asyncio.Semaphore(args.concurrency)
    rows: list[dict] = []
    async with PoliteClient(cache_ttl_seconds=args.cache_ttl) as client:

        async def one(c: Company):
            async with sem:
                r = await run_company(client, c, run_id, live)
                live.finish(r)
                rows.append(r)
                log.info(
                    "[%d/%d] %-34s %-15s %-10s %s %s",
                    len(rows), len(companies), c.name[:34], r["adapter"] or "-", r["status"],
                    f"{r['jobs_returned']} jobs (+{r.get('new', 0)} new, -{r.get('closed', 0)} closed)"
                    if r["status"] == "OK" else "",
                    (r.get("error") or "")[:90],
                )  # fmt: skip

        await asyncio.gather(*(one(c) for c in companies))
    from jobhunt.adapters.generic_browser import shutdown_browser

    live.phase("scraping", "all companies finished; closing the browser")
    await shutdown_browser()
    return rows


def save(rows: list[dict], run_id: int) -> None:
    now = utcnow()
    by_name = {r["company_name"]: r for r in rows}
    with SessionLocal() as s:
        run = s.get(ScrapeRun, run_id)
        for c in s.scalars(select(Company).where(Company.name.in_(list(by_name)))):
            r = by_name[c.name]
            if r["status"] == "NO_ADAPTER":
                continue  # keep discovery's status/error for companies we can't fetch yet
            c.adapter_tag = r["adapter"]
            c.status = r["status"]
            c.error = r.get("error")
            c.last_note = r.get("note")
            c.last_run_at = now
            run.companies_attempted += 1
            if r["status"] == "OK":
                c.last_success_at = now
                run.companies_ok += 1
                run.jobs_seen += r["jobs_returned"] or 0
                run.jobs_new += r.get("new", 0)
                run.jobs_updated += r.get("updated", 0)
                run.jobs_closed += r.get("closed", 0)
            else:
                run.companies_failed += 1
                s.add(RunError(run=run, company_name=c.name, url=c.api_endpoint or c.careers_url,
                               error=f"{r['status']}: {r.get('error')}", created_at=now))  # fmt: skip
        run.finished_at = utcnow()
        run.status = "done"
        s.commit()
        log.info(
            "run %d: %d companies OK, %d failed; %d jobs seen, %d new, %d updated, %d closed",
            run.id, run.companies_ok, run.companies_failed, run.jobs_seen, run.jobs_new,
            run.jobs_updated, run.jobs_closed,
        )  # fmt: skip
    write_new_jobs_csv(run_id)
    write_coverage_csv()


def write_new_jobs_csv(run_id: int) -> None:
    out_dir = get_settings().data_dir / "scrape" / "new_jobs"
    out_dir.mkdir(parents=True, exist_ok=True)
    cols = ["company_name", "role_title", "location_raw", "posted_date", "apply_url", "source_url",
            "files_dir"]  # fmt: skip
    with SessionLocal() as s:
        q = (
            select(JobRow)
            .join(NewJobEvent, NewJobEvent.job_pk == JobRow.id)
            .where(NewJobEvent.run_id == run_id)
            .order_by(JobRow.company_name, JobRow.role_title)
        )
        jobs = list(s.scalars(q))
    path = out_dir / f"run_{run_id}.csv"
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for j in jobs:
            w.writerow([getattr(j, c) for c in cols])
    log.info("new jobs this run: %d -> %s", len(jobs), path)


def write_coverage_csv() -> None:
    """adapter_coverage.csv for ALL companies, from the DB + latest per-company results."""
    data = get_settings().data_dir
    disc = {}
    disc_csv = data / "discovery" / "discovery_results.csv"
    if disc_csv.exists():
        with disc_csv.open() as f:
            disc = {r["company_name"]: r for r in csv.DictReader(f)}
    rows = []
    with SessionLocal() as s:
        for c in s.scalars(select(Company).order_by(Company.name)):
            d = disc.get(c.name, {})
            ref = company_ref(c)
            a = adapter_for(ref)
            note = c.last_note
            ran = c.last_run_at is not None and c.adapter_tag is not None
            rows.append({
                "company_name": c.name,
                "sector": c.sector,
                "discovery_status": d.get("status"),
                "detected_platform": ref.platform,
                "adapter": a.name if a else None,
                "status": c.status if ran else ("NOT_RUN" if a else "NO_ADAPTER"),
                "jobs_returned": c.last_job_count if ran and c.status == "OK" else None,
                "last_success_at": c.last_success_at.isoformat(timespec="seconds") if c.last_success_at else None,
                "error": c.error if ran else d.get("error"),
                "note": note,
                "duration_s": None,
                "checked_at": c.last_run_at.isoformat(timespec="seconds") if c.last_run_at else None,
            })  # fmt: skip
    out = data / "discovery" / "adapter_coverage.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COVERAGE_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    log.info("wrote %s (%d rows)", out, len(rows))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--company", action="append")
    ap.add_argument("--adapter", action="append", help="only companies handled by this adapter")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--cache-ttl", type=float, default=3600, help="HTTP cache seconds")
    ap.add_argument("--trigger", default="cli")
    ap.add_argument("--exact", action="store_true", help="--company values are exact names")
    args = ap.parse_args()
    log_path = get_settings().data_dir / "scrape" / "scrape.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_path)],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # a stop request (SIGTERM) unwinds normally, so the run is marked 'failed', not left 'running'
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
