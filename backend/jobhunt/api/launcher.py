"""Start scrapes from the API / scheduler as a child process (`python -m jobhunt.scrape`).

A separate process keeps the API responsive (scrapes run for hours and drive a browser) and
uses exactly the same code path as `make scrape`. A manual scrape runs alone: a request gets 409
while any scrape (ours, the scheduler's, or one started from the CLI) is still running. The
scheduler runs one scrape per lane ('fast', 'slow') side by side; its runs are labelled
"auto <lane>: ..." so each lane can tell whether its own run is still going.

Recovery: `recover()` (called every minute by api/scheduler.py and once at API start-up) marks
runs whose process died as 'interrupted' and relaunches them with `--resume`, so a run keeps
going after a crash, a reboot or a restart of the backend (see jobhunt/checkpoint.py).
A run's process is started in its own session, so restarting the API does NOT stop it.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobhunt import checkpoint
from jobhunt.models import ScrapeRun
from jobhunt.settings import REPO_ROOT, get_settings
from jobhunt.util import utcnow

log_ = logging.getLogger(__name__)

_lock = threading.Lock()
_procs: dict[str | None, tuple[subprocess.Popen, datetime]] = {}  # lane (None = manual) -> child


class AlreadyRunning(Exception):
    pass


def log_file() -> Path:
    return get_settings().data_dir / "scrape" / "api_scrape.log"


def lane_scope(lane: str) -> str:
    return f"auto {lane}:"


def active_runs(session: Session) -> list[ScrapeRun]:
    """Scrape runs some process is still working on (see checkpoint.is_alive)."""
    runs = session.scalars(
        select(ScrapeRun)
        .where(ScrapeRun.kind == "scrape", ScrapeRun.status == checkpoint.RUNNING)
        .order_by(ScrapeRun.id.desc())
    )
    return [r for r in runs if checkpoint.is_alive(r)]


def lane_of(run: ScrapeRun) -> str | None:
    """'fast' / 'slow' for scheduler chunks (from their "auto <lane>:" scope), None = manual."""
    scope = run.scope or ""
    if run.trigger == "schedule" and scope.startswith("auto "):
        return scope.split()[1].rstrip(":")
    return None


def active_run(session: Session) -> ScrapeRun | None:
    runs = active_runs(session)
    return runs[0] if runs else None


def child(lane: str | None = "*") -> tuple[int | None, datetime | None]:
    """(pid, started_at) of a running scrape child: of `lane`, or of any lane with "*"."""
    for k, (proc, started) in list(_procs.items()):
        if (lane == "*" or k == lane) and proc.poll() is None:
            return proc.pid, started
    return None, None


def lane_busy(session: Session, lane: str) -> str | None:
    """Why the scheduler can't start a `lane` chunk now (None = it can)."""
    if (pid := child(lane)[0]) is not None:
        return f"{lane} lane child pid {pid} running"
    if (pid := child(None)[0]) is not None:
        return f"manual scrape pid {pid} running"
    for r in active_runs(session):
        scope = r.scope or ""
        if (
            r.trigger != "schedule"
            or scope.startswith(lane_scope(lane))
            or not scope.startswith("auto ")
        ):
            return f"run {r.id} ({r.trigger}, {scope or 'all'}) running"
    return None


def start(
    session: Session,
    *,
    trigger: str,
    companies: list[str] | None = None,
    adapters: list[str] | None = None,
    concurrency: int = 8,
    batch: str | None = None,
    scope: str | None = None,
    lane: str | None = None,
    resume_run_id: int | None = None,
) -> tuple[int, datetime]:
    """Start a scrape child. `lane` (scheduler only) lets a fast and a slow chunk run together.
    `resume_run_id` continues that run instead of starting a new one (its stored options win)."""
    with _lock:
        if lane is not None:
            if why := lane_busy(session, lane):
                raise AlreadyRunning(why)
        else:
            pid, _ = child()
            if pid is not None:
                raise AlreadyRunning(f"a scrape started from the API is still running (pid {pid})")
            if (r := active_run(session)) is not None:
                raise AlreadyRunning(f"scrape run {r.id} (started {r.started_at:%Y-%m-%d %H:%M} UTC, "
                                     f"trigger {r.trigger}) is still running")  # fmt: skip
        cmd = [sys.executable, "-m", "jobhunt.scrape", "--trigger", trigger,
               "--concurrency", str(concurrency)]  # fmt: skip
        if resume_run_id is not None:
            cmd += ["--resume", str(resume_run_id)]
        if companies:
            cmd.append("--exact")
            for c in companies:
                cmd += ["--company", c]
        for a in adapters or []:
            cmd += ["--adapter", a]
        if batch:
            cmd += ["--batch", batch]
        if scope:
            cmd += ["--scope", scope]
        path = log_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as log:
            log.write(f"\n=== {utcnow():%Y-%m-%d %H:%M:%S} UTC: {' '.join(cmd[1:])}\n")
            log.flush()
            proc = subprocess.Popen(
                cmd,
                cwd=REPO_ROOT / "backend",
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,  # not killed by the dev server's --reload restarts
            )
        started = utcnow()
        _procs[lane] = (proc, started)
        if resume_run_id is not None:
            checkpoint.reserve_for_resume(session, resume_run_id, proc.pid)
        return proc.pid, started


def resume(session: Session, run_id: int) -> tuple[int, datetime]:
    """Relaunch an interrupted / failed run with the companies it hasn't finished."""
    run = session.get(ScrapeRun, run_id)
    if run is None or run.kind != "scrape":
        raise checkpoint.NotResumable(f"run {run_id}: no such scrape run")
    if run.status in (checkpoint.DONE, checkpoint.CANCELLED):
        raise checkpoint.NotResumable(f"run {run_id} is {run.status}")
    if not run.planned:
        raise checkpoint.NotResumable(
            f"run {run_id} has no company plan (started before checkpoints)"
        )
    if run.status == checkpoint.RUNNING:
        if checkpoint.is_alive(run):
            raise AlreadyRunning(f"run {run_id} is still running (pid {run.pid})")
        checkpoint.mark_orphans(session)
    return start(session, trigger=run.trigger, lane=lane_of(run), resume_run_id=run_id,
                 concurrency=int((run.options or {}).get("concurrency", 8)))  # fmt: skip


def recover(session: Session) -> list[int]:
    """Mark dead runs interrupted and resume every resumable one. Returns resumed run ids."""
    checkpoint.mark_orphans(session)
    resumed = []
    for run in checkpoint.resume_targets(session):
        try:
            pid, _ = resume(session, run.id)
        except (AlreadyRunning, checkpoint.NotResumable) as e:
            log_.info("run %d not resumed now: %s", run.id, e)
            continue
        log_.warning("resumed interrupted run %d (%s) as pid %d", run.id, run.scope or "all", pid)
        resumed.append(run.id)
    return resumed


def cancel(session: Session, run_id: int) -> bool:
    """Stop a run for good: mark it 'cancelled' (never resumed) and stop its process if it is
    on this machine. Returns whether a process was signalled."""
    run = session.get(ScrapeRun, run_id)
    if run is None:
        raise checkpoint.NotResumable(f"run {run_id}: no such run")
    if run.status not in (checkpoint.RUNNING, checkpoint.INTERRUPTED, checkpoint.FAILED):
        return False
    alive = checkpoint.is_alive(run)
    run.status, run.finished_at = checkpoint.CANCELLED, utcnow()
    session.commit()
    if alive and run.host == checkpoint.this_host() and run.pid:
        try:
            os.killpg(run.pid, signal.SIGTERM)  # API-started children lead their own group
        except ProcessLookupError:
            try:
                os.kill(run.pid, signal.SIGTERM)  # started from a terminal
            except ProcessLookupError:
                return False
        return True
    return False
