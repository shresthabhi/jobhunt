"""Scrape-run lifecycle and checkpoints: a run that stops part-way picks up where it stopped.

How it works
------------
1. `create_run` writes the ScrapeRun row with the full list of company ids the run must cover
   (`planned`) and the options it was started with (`options`).
2. After EACH company, `record_company` commits that company's result in one transaction: its
   company_runs row (the checkpoint), its status on the companies table, the run's running
   totals and, for failures, a run_errors row. Jobs themselves were already committed by
   storage.persist_company, which is idempotent (upsert on company + job id).
3. While working, the scrape process refreshes `heartbeat_at` every HEARTBEAT_EVERY_S seconds
   and stores its `pid` and `host`.
4. If the process is stopped (Ctrl-C, SIGTERM) the run is marked `interrupted`. If it dies
   without a chance to clean up (kill -9, power loss, crash) it stays `running` but its
   heartbeat goes stale and its pid is gone; `mark_orphans` turns it into `interrupted`.
5. `resume_targets` lists interrupted runs that may be resumed automatically; the API's
   recovery tick (api/scheduler.py) relaunches each with `python -m jobhunt.scrape --resume ID`,
   which re-runs only `planned` minus the companies that already have a checkpoint row.

The company that was in flight when the process died is simply scraped again: its jobs upsert
onto the same rows, and the on-disk HTTP cache (crawl/polite.py) makes the repeat requests cheap.
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobhunt import run_history
from jobhunt.db import SessionLocal
from jobhunt.models import Company, CompanyRun, RunError, ScrapeRun
from jobhunt.util import utcnow

log = logging.getLogger("jobhunt.checkpoint")

HEARTBEAT_EVERY_S = 30
# Without a fresh heartbeat for this long (and with no live pid on this host) a 'running' run is
# considered dead. Generous, so a busy machine or a slow save never looks like a crash.
HEARTBEAT_STALE_S = 180
MAX_AUTO_RESUMES = 5  # a run that keeps dying is left for a person to look at
RESUME_WITHIN = timedelta(
    hours=48
)  # older interrupted runs are left alone (the planner covers them)
LEGACY_STALE = timedelta(hours=12)  # runs from before heartbeats existed

RUNNING, DONE, FAILED, INTERRUPTED, CANCELLED = (
    "running", "done", "failed", "interrupted", "cancelled",
)  # fmt: skip


def this_host() -> str:
    return socket.gethostname()


def _pid_alive(pid: int | None, module: str = "jobhunt.scrape") -> bool:
    """Is `pid` a live worker running `python -m <module>`? Checks the command line too, because
    after a reboot an unrelated process may have been given the dead worker's pid. Scrapes use
    the default; the matching launcher passes "jobhunt.matching"."""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # exists, owned by someone else: not ours
        return False
    try:
        out = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True,
                             text=True, timeout=5)  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return True  # can't tell: assume alive rather than start a duplicate
    return module in out.stdout


def is_alive(run: ScrapeRun) -> bool:
    """Is some process still working on this 'running' run?

    On the machine that runs it, the pid decides (a laptop asleep for hours has a stale
    heartbeat but a live process). Elsewhere only the heartbeat can tell."""
    if run.status != RUNNING:
        return False
    if run.host == this_host() and run.pid:
        return _pid_alive(run.pid)
    now = utcnow()
    if run.heartbeat_at is not None:
        return run.heartbeat_at > now - timedelta(seconds=HEARTBEAT_STALE_S)
    return run.started_at > now - LEGACY_STALE


# ---------------------------------------------------------------- writer side (scrape process)


def create_run(*, kind: str = "scrape", trigger: str, scope: str | None, company_ids: list[int],
               options: dict) -> int:  # fmt: skip
    with SessionLocal() as s:
        now = utcnow()
        run = ScrapeRun(
            kind=kind, trigger=trigger, scope=scope, started_at=now, status=RUNNING,
            planned=list(company_ids), options=options, pid=os.getpid(), host=this_host(),
            heartbeat_at=now, resume_count=0,
        )  # fmt: skip
        s.add(run)
        s.commit()
        return run.id


def done_company_ids(session: Session, run_id: int) -> set[int]:
    return set(session.scalars(select(CompanyRun.company_id).where(CompanyRun.run_id == run_id)))


class NotResumable(Exception):
    pass


def claim(run_id: int) -> tuple[ScrapeRun, list[Company]]:
    """Take over run `run_id` in this process: returns the run and the companies still to do."""
    with SessionLocal() as s:
        run = s.get(ScrapeRun, run_id)
        if run is None or run.kind != "scrape":
            raise NotResumable(f"run {run_id}: no such scrape run")
        if run.status in (DONE, CANCELLED):
            raise NotResumable(f"run {run_id} is {run.status}")
        if run.status == RUNNING and run.pid != os.getpid() and is_alive(run):
            raise NotResumable(f"run {run_id} is still running (pid {run.pid} on {run.host})")
        if not run.planned:
            raise NotResumable(f"run {run_id} has no company plan (started before checkpoints)")
        finished = done_company_ids(s, run_id)
        todo = [cid for cid in run.planned if cid not in finished]
        by_id = {c.id: c for c in s.scalars(select(Company).where(Company.id.in_(todo)))}
        if run.status != RUNNING:  # resumed by hand; launcher.reserve_for_resume counted its own
            run.resume_count = (run.resume_count or 0) + 1
        run.status, run.finished_at = RUNNING, None
        run.pid, run.host, run.heartbeat_at = os.getpid(), this_host(), utcnow()
        s.commit()
        log.info("resuming run %d: %d of %d companies left", run_id, len(todo), len(run.planned))
        return run, [by_id[cid] for cid in todo if cid in by_id]


def heartbeat(run_id: int) -> None:
    with SessionLocal() as s:
        run = s.get(ScrapeRun, run_id)
        if run is not None and run.status == RUNNING:
            run.heartbeat_at = utcnow()
            s.commit()


def record_company(run_id: int, row: dict) -> None:
    """Checkpoint one finished company (see module docstring). NO_ADAPTER rows only touch the
    run's live view: the company wasn't attempted, so neither its status nor history change.
    The same goes for DEFERRED (its host was refusing us, so it was not contacted)."""
    if row["status"] in ("NO_ADAPTER", "DEFERRED"):
        return
    now = utcnow()
    with SessionLocal() as s:
        run = s.get(ScrapeRun, run_id)
        c = (
            s.get(Company, row["company_id"])
            if row.get("company_id") is not None
            else s.scalar(select(Company).where(Company.name == row["company_name"]))
        )
        if run is None or c is None:
            return
        row.setdefault("company_id", c.id)
        c.adapter_tag = row.get("adapter")
        c.status = row["status"]
        c.error = row.get("error")
        c.last_note = row.get("note")
        c.last_run_at = now
        run.companies_attempted += 1
        if row["status"] == "OK":
            c.last_success_at = now
            run.companies_ok += 1
            run.jobs_seen += row.get("jobs_returned") or 0
            run.jobs_new += row.get("new", 0) or 0
            run.jobs_updated += row.get("updated", 0) or 0
            run.jobs_closed += row.get("closed", 0) or 0
        else:
            run.companies_failed += 1
            s.add(RunError(run=run, company_name=c.name, url=c.api_endpoint or c.careers_url,
                           error=f"{row['status']}: {row.get('error')}", created_at=now))  # fmt: skip
        s.add_all(run_history.rows_from_results(run_id, [row]))
        run.heartbeat_at = now
        s.commit()


def finish(run_id: int, status: str, error: str | None = None) -> None:
    """Close the run. Only a run still marked 'running' changes (a cancel wins over a stop)."""
    with SessionLocal() as s:
        run = s.get(ScrapeRun, run_id)
        if run is None or run.status != RUNNING:
            return
        run.status, run.finished_at = status, utcnow()
        if error:
            s.add(RunError(run=run, company_name=None, url=None, error=error[:1000],
                           created_at=utcnow()))  # fmt: skip
        s.commit()


# ---------------------------------------------------------------- supervisor side (API process)


def mark_orphans(session: Session) -> list[int]:
    """'running' scrape runs whose process is gone -> 'interrupted'. Returns their ids."""
    out = []
    for run in session.scalars(
        select(ScrapeRun).where(ScrapeRun.kind == "scrape", ScrapeRun.status == RUNNING)
    ):
        if not is_alive(run):
            run.status, run.finished_at = INTERRUPTED, utcnow()
            session.add(RunError(run=run, company_name=None, url=None, created_at=utcnow(),
                                 error="run interrupted: its process stopped without finishing"))  # fmt: skip
            out.append(run.id)
    session.commit()
    return out


def resume_targets(session: Session) -> list[ScrapeRun]:
    """Interrupted runs worth resuming automatically (newest first)."""
    return list(session.scalars(
        select(ScrapeRun)
        .where(
            ScrapeRun.kind == "scrape",
            ScrapeRun.status == INTERRUPTED,
            ScrapeRun.planned.is_not(None),
            ScrapeRun.resume_count < MAX_AUTO_RESUMES,
            ScrapeRun.started_at > utcnow() - RESUME_WITHIN,
        )
        .order_by(ScrapeRun.id.desc())
    ))  # fmt: skip


def reserve_for_resume(session: Session, run_id: int, pid: int) -> None:
    """Called by the launcher right after spawning the resume child: mark the run running so a
    second recovery tick can't launch it again before the child has claimed it. The resume is
    counted here, so a child that dies before claiming still uses up one of MAX_AUTO_RESUMES."""
    run = session.get(ScrapeRun, run_id)
    run.resume_count = (run.resume_count or 0) + 1
    run.status, run.finished_at = RUNNING, None
    run.pid, run.host, run.heartbeat_at = pid, this_host(), utcnow()
    session.commit()
