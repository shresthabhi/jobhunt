"""Run adapters for every company, store the jobs, and record coverage.

    uv run python -m jobhunt.scrape [--company NAME] [--adapter TAG] [--batch 3/9] [--concurrency 8]
    uv run python -m jobhunt.scrape --resume RUN_ID     # finish a stopped/crashed run

Per company: pick the adapter (registry order), fetch + normalize, download linked JD files,
upsert into the jobs table and data/jobs/{slug}/{job}/ (see storage.py), mark vanished jobs
inactive (only after a complete, successful fetch), log new jobs, then checkpoint the company
(checkpoint.record_company: companies table, company_runs, run totals). At the end the run is
closed and reports.py writes data/discovery/adapter_coverage.csv and new_jobs/run_{id}.csv.
A stopped or crashed run resumes with only the companies it had not finished (checkpoint.py).

Coverage status: OK (adapter ran; 0 jobs is a valid result), BLOCKED (robots.txt / bot
protection), FAILED (other error, with reason), NO_ADAPTER (discovery status kept in the CSV).
DEFERRED (its host answered only bot checks this run, so it wasn't contacted) is not recorded: the
company keeps its last status and stays due.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import statistics
import sys
import time

from sqlalchemy import func, select

from jobhunt import attachments, batching, checkpoint, live, planner, reports, run_history
from jobhunt.adapters.base import finalize_job
from jobhunt.adapters.registry import adapter_for
from jobhunt.adapters.runner import company_ref, paused
from jobhunt.crawl import progress
from jobhunt.crawl.polite import HostDeferred, PoliteClient, RobotsDisallowed
from jobhunt.db import SessionLocal
from jobhunt.live import LiveProgress
from jobhunt.models import Company, CompanyRun, ScrapeRun
from jobhunt.models import Job as JobRow
from jobhunt.settings import get_settings
from jobhunt.storage import persist_company
from jobhunt.util import utcnow

log = logging.getLogger("jobhunt.scrape")
COMPANY_TIMEOUT_S = 3 * 3600  # ceiling: big Workday boards at 3 s/request take a while
TIMEOUT_FLOOR_S = 600  # per-company limit = 3x its typical duration, at least this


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
    """Link each job to its files in the shared store (jobhunt.attachments): one copy per file,
    and a URL already fetched (by any job, any company) is not downloaded again."""
    out: dict[str, list[dict]] = {}
    for job, raw in zip(jobs, raws, strict=True):
        if not raw.attachments:
            continue
        entries = []
        for url in raw.attachments:
            try:
                entries.append(await attachments.fetch(client, url))
            except Exception as e:  # noqa: BLE001 - record, never fail the job for an attachment
                entries.append(
                    {"url": url, "file": None, "error": f"{type(e).__name__}: {e}"[:300]}
                )
        out[job.job_id] = entries
    return out


def typical_durations() -> dict[int, float]:
    """company id -> median duration of its last successful runs (for per-company time limits)."""

    by: dict[int, list[float]] = {}
    with SessionLocal() as s:
        q = (
            select(CompanyRun.company_id, CompanyRun.duration_s)
            .where(CompanyRun.status == "OK", CompanyRun.duration_s.is_not(None))
            .order_by(CompanyRun.finished_at.desc())
        )
        for cid, d in s.execute(q):
            if len(lst := by.setdefault(cid, [])) < 5:
                lst.append(d)
    return {cid: statistics.median(v) for cid, v in by.items() if v}


def timeouts_in_a_row() -> dict[int, int]:
    """company id -> how many of its latest runs in a row hit the per-company time limit."""
    out: dict[int, int] = {}
    ended: set[int] = set()
    with SessionLocal() as s:
        q = select(CompanyRun.company_id, CompanyRun.error).order_by(CompanyRun.finished_at.desc())
        for cid, error in s.execute(q):
            if cid in ended:
                continue
            if (error or "").startswith("TimeoutError: stopped after"):
                out[cid] = out.get(cid, 0) + 1
            else:
                ended.add(cid)
    return out


def _incremental_hints(c: Company, run_id: int) -> dict:
    """Last successful run of this company (before this run) and the jobs we already hold a
    description for, by job id and by source URL. Adapters that read a detail page per job
    skip it for these jobs (a description, once stored, is kept; see docs/cache-and-storage.md)."""
    with SessionLocal() as s:
        last_ok = s.scalar(
            select(func.max(CompanyRun.finished_at)).where(
                CompanyRun.company_id == c.id,
                CompanyRun.status == "OK",
                CompanyRun.run_id != run_id,
            )
        )
        known = s.execute(
            select(JobRow.job_id, JobRow.source_url).where(
                JobRow.company_name == c.name, JobRow.description_text.is_not(None)
            )
        ).all()
    return {
        "last_success_at": last_ok,
        "known_ids": frozenset(jid for jid, _ in known),
        "known_urls": {url: jid for jid, url in known if url},
    }


async def run_company(
    client: PoliteClient,
    c: Company,
    run_id: int,
    live: LiveProgress | None = None,
    timeout_s: float = COMPANY_TIMEOUT_S,
) -> dict:
    ref = company_ref(c)
    proto = adapter_for(ref)
    if proto is not None:
        ref = ref.model_copy(update=_incremental_hints(c, run_id))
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
    if minimum_timeout := getattr(adapter, "minimum_timeout_seconds", None):
        timeout_s = min(max(timeout_s, minimum_timeout(ref)), COMPANY_TIMEOUT_S)
    t0 = time.monotonic()
    try:
        try:
            raws = await asyncio.wait_for(adapter.fetch_jobs(ref, client), timeout_s)
        except TimeoutError as e:
            raise TimeoutError(
                f"stopped after {timeout_s / 60:.0f} min (limit from this company's usual time; "
                "doubled for the next try)"
            ) from e
        progress.stage(f"normalizing {len(raws)} jobs")
        jobs = [finalize_job(adapter.normalize(r, ref)) for r in raws]
        if any(r.attachments for r in raws):
            progress.stage("downloading attachments")
        linked_files = await _download_attachments(client, ref, jobs, raws)
        progress.stage("waiting for the database (another company is saving)")
        async with _PERSIST_LOCK:
            progress.stage(f"saving {len(jobs)} jobs and their files")
            res = await asyncio.to_thread(
                persist_company, c.id, ref, jobs, raws, run_id,
                not getattr(adapter, "partial", False), linked_files,
            )  # fmt: skip
    except HostDeferred as e:  # never contacted: not a failure of this company
        row.update(status="DEFERRED", jobs_returned=None, error=str(e))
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
            continuing=res.continuing,
            listing_only=res.listing_only,
            complete=not getattr(adapter, "partial", False),
            closing_skipped=res.closing_skipped,
        )
    note = getattr(adapter, "last_note", None)
    if row.get("closing_skipped"):
        note = f"{note or ''}; closing skipped: {row['closing_skipped']}".lstrip("; ")
    row["note"] = note
    row["duration_s"] = round(time.monotonic() - t0, 1)
    return row


def _scope(args) -> str | None:
    if getattr(args, "scope", None):
        return args.scope
    if getattr(args, "batch", None):
        return batching.label(*batching.parse(args.batch))
    return ",".join(args.company or args.adapter or []) or None


def select_companies(args) -> list[Company]:
    """The companies a new run covers, from --company / --exact / --adapter / --batch."""
    with SessionLocal() as s:
        companies = list(s.scalars(select(Company).order_by(Company.name)))
    if getattr(args, "exact", False) and args.company:
        # in the order given: the planner puts the companies that most need a run first, and a run
        # may stop early when a shared host refuses us
        by_name = {c.name: c for c in companies}
        companies = [by_name[n] for n in dict.fromkeys(args.company) if n in by_name]
    elif args.company:
        needles = [n.lower() for n in args.company]
        companies = [c for c in companies if any(n in c.name.lower() for n in needles)]
    else:  # not asked for by name
        companies = [c for c in companies if c.name not in paused()]
    if args.adapter:
        companies = [
            c for c in companies if (a := adapter_for(company_ref(c))) and a.name in args.adapter
        ]
    if getattr(args, "batch", None):
        companies = batching.select(companies, *batching.parse(args.batch))
    return companies


async def run(args) -> list[dict]:
    """Start a new run (or resume one with --resume ID), scrape, close the run.

    Every company is checkpointed as soon as it finishes (checkpoint.record_company), so the
    only thing lost when the process dies is the work on companies still in flight. A stop
    (Ctrl-C / SIGTERM) marks the run 'interrupted' and the API resumes it; an unexpected error
    marks it 'failed' (resumable by hand: --resume ID or POST /runs/{id}/resume)."""
    previous_done: list[dict] = []
    if getattr(args, "resume", None):
        run_row, companies = checkpoint.claim(args.resume)
        run_id, opts = run_row.id, run_row.options or {}
        args.concurrency = opts.get("concurrency", args.concurrency)
        args.cache_ttl = opts.get("cache_ttl", args.cache_ttl)
        args.trigger, args.scope = run_row.trigger, run_row.scope
        total = len(run_row.planned or [])
        todo = {c.name for c in companies}  # these are redone: drop their old live entries
        previous_done = [
            d
            for d in (live.read_snapshot(run_id) or {}).get("done") or []
            if d.get("company") not in todo
        ]
    else:
        companies = select_companies(args)
        total = len(companies)
        run_id = checkpoint.create_run(
            trigger=args.trigger,
            scope=_scope(args),
            company_ids=[c.id for c in companies],
            options={"concurrency": args.concurrency, "cache_ttl": args.cache_ttl},
        )
    try:
        rows = await _run(args, companies, run_id, total, previous_done)
    except (KeyboardInterrupt, SystemExit, asyncio.CancelledError) as e:
        checkpoint.finish(run_id, checkpoint.INTERRUPTED, f"run stopped: {type(e).__name__}")
        raise
    except BaseException as e:
        checkpoint.finish(run_id, checkpoint.FAILED, f"run aborted: {type(e).__name__}: {e}")
        raise
    return rows


async def _heartbeat(run_id: int) -> None:
    while True:
        await asyncio.sleep(checkpoint.HEARTBEAT_EVERY_S)
        try:
            await asyncio.to_thread(checkpoint.heartbeat, run_id)
        except Exception:  # noqa: BLE001 - a missed beat must never stop the scrape
            log.exception("heartbeat failed")


async def _run(
    args, companies: list[Company], run_id: int, total: int, previous_done: list[dict]
) -> list[dict]:
    live_progress = LiveProgress(
        run_id,
        trigger=args.trigger,
        scope=_scope(args),
        concurrency=args.concurrency,
        total=total,
        done=previous_done,
    )
    flusher = asyncio.create_task(live_progress.run_flusher())
    beat = asyncio.create_task(_heartbeat(run_id))
    try:
        rows = await _scrape_all(args, companies, run_id, live_progress)
        live_progress.phase("saving", "closing the run, writing the new-jobs CSV and coverage")
        await asyncio.to_thread(finish_run, run_id)
    except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
        live_progress.stop("interrupted")  # matches scrape_runs.status; it will be resumed
        flusher.cancel()
        raise
    except BaseException:
        live_progress.stop("failed")
        flusher.cancel()
        raise
    finally:
        beat.cancel()
    live_progress.stop("done")
    await flusher
    return rows


async def _scrape_all(
    args, companies: list[Company], run_id: int, live_progress: LiveProgress
) -> list[dict]:
    live_progress.phase("scraping", f"{len(companies)} companies, {args.concurrency} at a time")
    sem = asyncio.Semaphore(args.concurrency)
    rows: list[dict] = []
    typical = typical_durations()
    timeouts = timeouts_in_a_row()
    async with PoliteClient(cache_ttl_seconds=args.cache_ttl) as client:

        async def one(c: Company):
            async with sem:
                limit = planner.timeout_for(
                    typical.get(c.id), TIMEOUT_FLOOR_S, COMPANY_TIMEOUT_S, timeouts.get(c.id, 0)
                )
                r = await run_company(client, c, run_id, live_progress, timeout_s=limit)
                live_progress.finish(r)
                async with _PERSIST_LOCK:  # checkpoint: this company is done for this run
                    await asyncio.to_thread(checkpoint.record_company, run_id, r)
                rows.append(r)
                log.info(
                    "[%d/%d] %-34s %-15s %-10s %s %s",
                    len(rows), len(companies), c.name[:34], r["adapter"] or "-", r["status"],
                    f"{r['jobs_returned']} jobs (+{r.get('new', 0)} new, -{r.get('closed', 0)} closed)"
                    if r["status"] == "OK" else "",
                    (r.get("error") or "")[:90],
                )  # fmt: skip

        tasks = [asyncio.create_task(one(c)) for c in companies]
        try:
            await asyncio.gather(*tasks)
        except BaseException:  # stop the other companies too: the run is over
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
    from jobhunt.adapters.generic_browser import shutdown_browser

    live_progress.phase("scraping", "all companies finished; closing the browser")
    await shutdown_browser()
    return rows


def finish_run(run_id: int) -> None:
    """Mark the run done and write its reports (per-company results are already saved)."""
    checkpoint.finish(run_id, checkpoint.DONE)
    with SessionLocal() as s:
        run = s.get(ScrapeRun, run_id)
        log.info(
            "run %d: %d companies OK, %d failed; %d jobs seen, %d new, %d updated, %d closed",
            run.id, run.companies_ok, run.companies_failed, run.jobs_seen, run.jobs_new,
            run.jobs_updated, run.jobs_closed,
        )  # fmt: skip
        try:  # catch up on runs that ended without history rows (never fails this run)
            run_history.backfill(s)
        except Exception:  # noqa: BLE001
            log.exception("run history backfill failed")
    reports.write_new_jobs_csv(run_id)
    reports.write_coverage_csv()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--company", action="append")
    ap.add_argument("--adapter", action="append", help="only companies handled by this adapter")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--cache-ttl", type=float, default=3600, help="HTTP cache seconds")
    ap.add_argument("--trigger", default="cli")
    ap.add_argument("--exact", action="store_true", help="--company values are exact names")
    ap.add_argument("--scope", help="label stored on the run (the scheduler sets 'auto: ...')")
    ap.add_argument("--batch", help="I/N: only batch I of N (see jobhunt/batching.py)")
    ap.add_argument(
        "--resume",
        type=int,
        metavar="RUN_ID",
        help="continue an interrupted/failed run with the companies it hadn't finished",
    )
    args = ap.parse_args()
    log_path = get_settings().data_dir / "scrape" / "scrape.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_path)],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # a stop request (SIGTERM) unwinds normally, so the run is marked 'interrupted' (resumable)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
