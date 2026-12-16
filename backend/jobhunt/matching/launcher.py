"""Start match runs as child processes and recover runs whose process died.

Same pattern as api/launcher.py: the child runs in its own session, so restarting the API
does not stop it. Only one match runs at a time.

`is_alive` trusts the pid without a host check, so one database must not be used by two
backends on different machines or containers at once: one would mark the other's runs
'interrupted'.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobhunt import checkpoint
from jobhunt.matching.config import LoadedConfig, load_config
from jobhunt.models import MatchConfig, MatchRun, ResumeProfile
from jobhunt.settings import REPO_ROOT, get_settings
from jobhunt.util import utcnow

MODULE = "jobhunt.matching"
STARTUP_GRACE = timedelta(minutes=1)  # a row whose pid is not stored yet counts as alive

_lock = threading.Lock()
_procs: dict[int, subprocess.Popen] = {}  # run id -> child


class AlreadyRunning(Exception):
    def __init__(self, run: MatchRun):
        super().__init__(
            f"a match is already running: resume {run.resume_id}, run {run.id} "
            f"({run.stage or run.status})"
        )
        self.run = run


def log_path(run_id: int):
    return get_settings().data_dir / "logs" / f"match-{run_id}.log"


def is_alive(run: MatchRun) -> bool:
    """Is some process still working on this queued/running run?"""
    proc = _procs.get(run.id)
    if proc is not None:
        if proc.poll() is None:  # poll() also reaps a dead child, so it is no zombie
            return True
        _procs.pop(run.id, None)
        return False
    if run.pid:
        return checkpoint._pid_alive(run.pid, MODULE)
    return utcnow() - run.created_at < STARTUP_GRACE


def active_run(session: Session) -> MatchRun | None:
    """The queued/running run whose process is alive, if any. A child that has already set
    its run to ok/failed but has not exited yet does not count."""
    for run_id, proc in list(_procs.items()):
        if proc.poll() is not None:
            _procs.pop(run_id, None)
    runs = session.scalars(
        select(MatchRun)
        .where(MatchRun.status.in_(("queued", "running")))
        .order_by(MatchRun.id.desc())
        .execution_options(populate_existing=True)  # the child changes rows behind our back
    )
    return next((r for r in runs if is_alive(r)), None)


def _reason(session: Session, resume_id: int, day: date, config_hash: str) -> str:
    """config_change when the latest earlier ok run of this resume on the same match day used
    a different config; else manual."""
    latest = session.scalars(
        select(MatchRun)
        .where(
            MatchRun.resume_id == resume_id,
            MatchRun.match_day == day,
            MatchRun.status == "ok",
        )
        .order_by(MatchRun.id.desc())
        .limit(1)
    ).first()
    return "config_change" if latest is not None and latest.config_hash != config_hash else "manual"


def _save_config(session: Session, loaded: LoadedConfig) -> None:
    if session.get(MatchConfig, loaded.sha256) is None:
        session.add(
            MatchConfig(
                hash=loaded.sha256,
                body=loaded.body,
                raw_text=loaded.raw_text,
                created_at=utcnow(),
            )
        )


def start(session: Session, resume_id: int) -> MatchRun:
    """Create a queued run for the resume and start its child. Raises ConfigError (bad
    scoring.yaml) or AlreadyRunning. The API checks that the resume exists and is extracted."""
    with _lock:
        loaded = load_config()
        if (busy := active_run(session)) is not None:
            raise AlreadyRunning(busy)
        resume = session.get(ResumeProfile, resume_id)
        if resume is None:
            raise ValueError(f"resume {resume_id} not found")
        _save_config(session, loaded)
        today = date.today()
        run = MatchRun(
            resume_id=resume_id,
            match_day=today,
            reason=_reason(session, resume_id, today, loaded.sha256),
            status="queued",
            config_hash=loaded.sha256,
            embedding_model=loaded.config.embedding.model,
            resume_schema_version=resume.schema_version,
            resume_extracted_at=resume.extracted_at,
            created_at=utcnow(),
        )
        session.add(run)
        session.commit()

        path = log_path(run.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as log:
            proc = subprocess.Popen(
                [sys.executable, "-m", MODULE, "--run", str(run.id)],
                cwd=REPO_ROOT / "backend",
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,  # not stopped by the dev server's --reload restarts
            )
        _procs[run.id] = proc
        run.pid = proc.pid
        session.commit()
        return run


def recover(session: Session) -> int:
    """Mark queued/running runs whose process is gone as failed / interrupted."""
    dead = [
        r
        for r in session.scalars(
            select(MatchRun)
            .where(MatchRun.status.in_(("queued", "running")))
            .execution_options(populate_existing=True)
        )
        if not is_alive(r)
    ]
    for r in dead:
        _mark_interrupted(r)
    if dead:
        session.commit()
    return len(dead)


def check(session: Session, run: MatchRun) -> MatchRun:
    """Mark this one run failed / interrupted if it is queued/running with no live process,
    as `recover` does, so a page never waits on a dead run."""
    if run.status in ("queued", "running") and not is_alive(run):
        _mark_interrupted(run)
        session.commit()
    return run


def _mark_interrupted(run: MatchRun) -> None:
    run.status, run.error, run.finished_at, run.stage = "failed", "interrupted", utcnow(), None
