"""Daily scheduled scrape (config.yaml `schedule`), enabled with JOBHUNT_SCHEDULER_ENABLED=true."""

from __future__ import annotations

import logging
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from jobhunt.api import launcher
from jobhunt.db import SessionLocal
from jobhunt.settings import load_user_config

log = logging.getLogger(__name__)
JOB_ID = "daily_scrape"
_scheduler: BackgroundScheduler | None = None


def schedule_config() -> tuple[str | None, str | None]:
    cfg = (load_user_config() or {}).get("schedule") or {}
    return cfg.get("daily_scrape_time"), cfg.get("timezone")


def _daily_scrape() -> None:
    with SessionLocal() as s:
        try:
            pid, _ = launcher.start(s, trigger="schedule")
            log.info("scheduled scrape started (pid %d)", pid)
        except launcher.AlreadyRunning as e:
            log.warning("scheduled scrape skipped: %s", e)


def start() -> None:
    global _scheduler
    at, tz = schedule_config()
    if not at:
        log.warning("scheduler enabled but config.yaml has no schedule.daily_scrape_time")
        return
    hour, minute = (int(x) for x in str(at).split(":"))
    _scheduler = BackgroundScheduler(timezone=tz or "UTC")
    _scheduler.add_job(
        _daily_scrape,
        CronTrigger(hour=hour, minute=minute, timezone=tz or "UTC"),
        id=JOB_ID,
        coalesce=True,  # several missed days -> one catch-up run
        max_instances=1,
        misfire_grace_time=None,  # missed while the Mac slept -> run as soon as it wakes
    )
    # The scheduler sleeps on a monotonic-clock wait, which stops while macOS sleeps, so a
    # wait for "07:00" can overshoot by hours. A no-op tick every minute makes it re-check the
    # wall clock regularly.
    _scheduler.add_job(lambda: None, "interval", seconds=60, id="clock_tick")
    _scheduler.start()
    log.info("daily scrape scheduled at %s (%s)", at, tz or "UTC")


def stop() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def next_run() -> datetime | None:
    if _scheduler is None or (job := _scheduler.get_job(JOB_ID)) is None:
        return None
    return job.next_run_time
