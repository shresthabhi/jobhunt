"""Scheduled scraping as a continuous queue inside a daytime window (config.yaml `schedule`),
enabled with JOBHUNT_SCHEDULER_ENABLED=true.

Two lanes run side by side, each one chunk at a time: 'slow' (Workday, browser sites, anything
whose typical run is long) and 'fast' (the rest), so a long Workday company never holds up the
quick Greenhouse ones. A manual scrape pauses both. A wall-clock tick every minute: for each
lane that is idle inside the window, plan its next chunk (jobhunt/planner.py: fast healthy companies first, slow ones next, last run's failures
late in the day, stale companies moved up) and start it. A chunk is about `chunk_minutes` of
estimated work, so when it ends the next one starts within a minute, planned from fresh stats.
Nothing waits for a fixed slot, and when every company is done for the day the scheduler idles.

Window end is soft: a running chunk finishes, nothing new starts. Companies not reached carry
over and, being stale, move up tomorrow. If the laptop was asleep or off, the scheduler simply
continues with the most overdue companies when it wakes inside the window.

Recovery runs on the same one-minute tick, inside or outside the window and even with the queue
disabled (JOBHUNT_AUTO_RESUME, default on): runs whose process died are resumed first
(launcher.recover), then the queue may start new chunks.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from jobhunt import planner
from jobhunt.api import launcher
from jobhunt.db import SessionLocal
from jobhunt.matching import launcher as match_launcher
from jobhunt.settings import load_user_config

log = logging.getLogger(__name__)
JOB_ID = "queue_tick"
DEFAULT_CHUNK_MINUTES = 10
DEFAULT_CHUNK_MAX_COMPANIES = 25
_scheduler: BackgroundScheduler | None = None
_queue_on = False


@dataclass(frozen=True)
class Window:
    tz: ZoneInfo
    start: time
    end: time
    chunk_minutes: float = DEFAULT_CHUNK_MINUTES
    chunk_max_companies: int = DEFAULT_CHUNK_MAX_COMPANIES

    def contains(self, now: datetime) -> bool:
        return self.start <= now.timetz().replace(tzinfo=None) < self.end

    def next_start(self, now: datetime) -> datetime:
        """The next time the window opens (today if it hasn't yet, else tomorrow)."""
        today = datetime.combine(now.date(), self.start, self.tz)
        return today if now < today else today + timedelta(days=1)


def _hhmm(v) -> time:
    h, m = (int(x) for x in str(v).split(":"))
    return time(h, m)


def window_config() -> Window | None:
    cfg = (load_user_config() or {}).get("schedule") or {}
    if not cfg.get("window_start") or not cfg.get("window_end"):
        return None
    w = Window(
        tz=ZoneInfo(cfg.get("timezone") or "UTC"),
        start=_hhmm(cfg["window_start"]),
        end=_hhmm(cfg["window_end"]),
        chunk_minutes=float(cfg.get("chunk_minutes") or DEFAULT_CHUNK_MINUTES),
        chunk_max_companies=int(cfg.get("chunk_max_companies") or DEFAULT_CHUNK_MAX_COMPANIES),
    )
    if w.end <= w.start:
        raise ValueError("schedule.window_end must be after window_start (same day)")
    return w


LANE_CONCURRENCY = {"fast": 8, "slow": 4}


def next_chunk(w: Window, now: datetime, lane: str | None = None) -> list[planner.Plan]:
    due, _ = planner.plan(now, w.tz)
    # companies run LANE_CONCURRENCY at a time, so a chunk of ~chunk_minutes wall time holds that
    # many times as much single-company work
    budget = w.chunk_minutes * 60 * (LANE_CONCURRENCY[lane] if lane else 1)
    return planner.next_chunk(due, budget, w.chunk_max_companies, lane)


def _tick() -> None:
    w = window_config()
    if w is None:
        return
    now = datetime.now(w.tz)
    if not w.contains(now):
        return
    with SessionLocal() as s:
        for lane in planner.LANES:
            if launcher.lane_busy(s, lane):
                continue  # this lane's chunk (or a manual scrape) is still running
            chunk = next_chunk(w, now, lane)
            if not chunk:
                continue  # this lane is done, cooling down or backing off for today
            est = sum(p.est_s for p in chunk) / 60
            scope = f"{launcher.lane_scope(lane)} {len(chunk)} companies, ~{est:.0f} min"
            try:
                pid, _ = launcher.start(
                    s,
                    trigger="schedule",
                    companies=[p.name for p in chunk],
                    scope=scope,
                    concurrency=LANE_CONCURRENCY[lane],
                    lane=lane,
                )
                log.info("scheduled chunk started (pid %d): %s", pid, scope)
            except launcher.AlreadyRunning:
                pass


def _recover() -> None:
    with SessionLocal() as s:
        launcher.recover(s)
    try:  # its own try: a matching error must not stop scrape recovery
        with SessionLocal() as s:
            match_launcher.recover(s)
    except Exception:  # noqa: BLE001
        log.exception("match run recovery failed")


def _make_tick(queue: bool, recovery: bool):
    def tick() -> None:
        if recovery:
            try:
                _recover()
            except Exception:  # noqa: BLE001 - never let recovery stop the queue
                log.exception("run recovery failed")
        if queue:
            _tick()

    return tick


def start(queue: bool = True, recovery: bool = True) -> None:
    """Start the one-minute tick: `recovery` resumes dead runs, `queue` starts new chunks."""
    global _scheduler, _queue_on
    w = window_config() if queue else None
    if queue and w is None:
        log.warning("scheduler enabled but config.yaml has no schedule.window_start/window_end")
        queue = False
    _queue_on = queue
    if not (queue or recovery):
        return
    _scheduler = BackgroundScheduler(timezone=str(w.tz) if w else "UTC")
    # Checking every minute against the wall clock also copes with macOS sleep, during which
    # the scheduler's monotonic-clock waits stop. The first tick runs right away, so runs that
    # were interrupted while the API was down are resumed at start-up. The time needs its zone:
    # APScheduler would read a bare one as schedule time, hours off on a server that runs on UTC.
    _scheduler.add_job(
        _make_tick(queue, recovery), "interval", seconds=60, id=JOB_ID, coalesce=True,
        max_instances=1, misfire_grace_time=None, next_run_time=datetime.now(UTC),
    )  # fmt: skip
    _scheduler.start()
    if recovery:
        log.info("run recovery on: interrupted scrape runs are resumed automatically")
    if w is not None:
        log.info(
            "scrape queue runs between %s and %s (%s), chunks of ~%.0f min",
            w.start.strftime("%H:%M"), w.end.strftime("%H:%M"), w.tz, w.chunk_minutes,
        )  # fmt: skip


def stop() -> None:
    global _scheduler, _queue_on
    _queue_on = False
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def status() -> dict:
    """Queue state for the API: what is due now, and why the rest is skipped."""
    w = window_config()
    if w is None:
        return {"lanes": {}, "due": 0, "due_minutes": 0.0, "skipped": {}, "next": []}
    now = datetime.now(w.tz)
    due, skipped = planner.plan(now, w.tz)
    kinds: dict[str, int] = {}
    for sk in skipped:
        k = sk.reason.split(";")[0].split(" until")[0]
        k = "host cooling down" if "cooling down" in k else k
        k = "failure backoff" if "failures in a row" in k else k
        kinds[k] = kinds.get(k, 0) + 1
    return {
        "lanes": {ln: sum(1 for p in due if p.lane == ln) for ln in planner.LANES},
        "due": len(due),
        "due_minutes": round(sum(p.est_s for p in due) / 60, 1),
        "skipped": kinds,
        "next": [{"name": p.name, "reason": p.reason, "lane": p.lane} for p in due[:10]],
    }


def next_run() -> datetime | None:
    """When the next chunk is expected to start (now, if companies are due inside the window)."""
    if _scheduler is None or not _queue_on or (w := window_config()) is None:
        return None
    now = datetime.now(w.tz)
    if w.contains(now) and planner.plan(now, w.tz)[0]:
        return now
    if w.contains(now):  # all done for today
        return datetime.combine(now.date() + timedelta(days=1), w.start, w.tz)
    return w.next_start(now)
