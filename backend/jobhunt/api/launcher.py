"""Start scrapes from the API / scheduler as a child process (`python -m jobhunt.scrape`).

A separate process keeps the API responsive (scrapes run for hours and drive a browser) and
uses exactly the same code path as `make scrape`. Only one scrape runs at a time: a second
request gets 409 while either our child or another scrape (e.g. one started from the CLI) is
still running.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobhunt.models import ScrapeRun
from jobhunt.settings import REPO_ROOT, get_settings
from jobhunt.util import utcnow

# A 'running' row older than this is from a process that died without cleaning up.
STALE_AFTER = timedelta(hours=12)

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_started_at: datetime | None = None


class AlreadyRunning(Exception):
    pass


def log_file() -> Path:
    return get_settings().data_dir / "scrape" / "api_scrape.log"


def active_run(session: Session) -> ScrapeRun | None:
    return session.scalar(
        select(ScrapeRun)
        .where(
            ScrapeRun.kind == "scrape",
            ScrapeRun.status == "running",
            ScrapeRun.started_at > utcnow() - STALE_AFTER,
        )
        .order_by(ScrapeRun.id.desc())
    )


def child() -> tuple[int | None, datetime | None]:
    """(pid, started_at) of our scrape child if it is still running."""
    if _proc is not None and _proc.poll() is None:
        return _proc.pid, _started_at
    return None, None


def start(
    session: Session,
    *,
    trigger: str,
    companies: list[str] | None = None,
    adapters: list[str] | None = None,
    concurrency: int = 8,
) -> tuple[int, datetime]:
    global _proc, _started_at
    with _lock:
        pid, _ = child()
        if pid is not None:
            raise AlreadyRunning(f"a scrape started from the API is still running (pid {pid})")
        if (r := active_run(session)) is not None:
            raise AlreadyRunning(f"scrape run {r.id} (started {r.started_at:%Y-%m-%d %H:%M} UTC, "
                                 f"trigger {r.trigger}) is still running")  # fmt: skip
        cmd = [sys.executable, "-m", "jobhunt.scrape", "--trigger", trigger,
               "--concurrency", str(concurrency)]  # fmt: skip
        if companies:
            cmd.append("--exact")
            for c in companies:
                cmd += ["--company", c]
        for a in adapters or []:
            cmd += ["--adapter", a]
        path = log_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as log:
            log.write(f"\n=== {utcnow():%Y-%m-%d %H:%M:%S} UTC: {' '.join(cmd[1:])}\n")
            log.flush()
            _proc = subprocess.Popen(
                cmd,
                cwd=REPO_ROOT / "backend",
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,  # not killed by the dev server's --reload restarts
            )
        _started_at = utcnow()
        return _proc.pid, _started_at
