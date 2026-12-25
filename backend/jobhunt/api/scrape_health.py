"""/analytics/scrape: is scraping healthy, day by day and company by company?

Unit of analysis = a company-day: a company's LAST attempt on a calendar day. The day is the day
its RUN started, in the schedule timezone from config.yaml, so a run that crosses midnight stays
on one day. Re-running one company three times in an afternoon counts once, with its final
result.

Per day:
  - attempted / OK / failed (FAILED + BLOCKED), new companies (first attempt ever that day)
  - transitions vs. the company's previous attempted day:
      stayed_ok   OK -> OK          regressed      OK -> failed     (good went bad)
      recovered   failed -> OK      still_failing  failed -> failed
      new_ok / new_failed           first attempt ever
  - duration percentiles (nearest-rank, so every value is a real observed duration) per cohort

Per company over the window (default 7 days), compared with its last attempted day before the
window (or, for companies first tried inside the window, its first attempt), one category:
  new           only one attempted day so far: nothing to compare yet
  flaky         status flipped 2+ times (baseline + window)
  healthy       OK before the window and every day in it
  recovered     latest attempt OK, after failing
  regressed     latest attempt failed, after being OK
  still_failing failed before the window and every day in it
plus flags: `added` (first attempt ever inside the window), `jobs_drop` (OK but returned far fewer jobs than its recent median - a silent
failure) and `slow` (latest duration well above its recent median).
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Select, and_, func, literal_column, or_, select
from sqlalchemy.orm import Session

from jobhunt.adapters.registry import adapter_for
from jobhunt.adapters.runner import company_ref, paused
from jobhunt.db import get_session
from jobhunt.models import Company, CompanyRun, Job, ScrapeRun
from jobhunt.settings import load_user_config
from jobhunt.util import utcnow

router = APIRouter(tags=["analytics"])

TRANSITIONS = ["stayed_ok", "recovered", "regressed", "still_failing", "new_ok", "new_failed"]
CATEGORIES = ["regressed", "flaky", "recovered", "new", "still_failing", "healthy"]
JOBS_DROP_MIN_BASELINE = 5  # median jobs below this: too small to call a drop
JOBS_DROP_RATIO = 0.5  # latest < 50% of the median of earlier OK attempts
SLOW_RATIO = 2.0  # latest duration > 2x the median of earlier attempts
SLOW_MIN_S = 30.0  # ...and at least this many seconds slower (ignore 0.2s -> 0.5s)
BASELINE_DAYS = 30  # history used for job/duration medians


class Pct(BaseModel):
    n: int
    mean: float | None
    p50: float | None
    p80: float | None
    p90: float | None
    p95: float | None
    p99: float | None
    max: float | None


class Day(BaseModel):
    date: date
    runs: int
    attempted: int
    ok: int
    failed: int
    blocked: int
    new_companies: int
    jobs_new: int
    transitions: dict[str, int]
    duration_ok: Pct
    duration_failed: Pct
    duration_unknown: int  # attempts without a recorded duration (log backfill)


class Cell(BaseModel):
    status: str
    duration_s: float | None
    jobs: int | None
    attempts: int


class CompanyHealth(BaseModel):
    id: int
    name: str
    adapter: str | None
    category: str
    flags: list[str]
    baseline_status: str | None  # last attempted day before the window (None = added in it)
    latest_status: str
    latest_at: datetime
    history: list[Cell | None]  # one per window day, oldest first
    ok_days: int
    attempted_days: int
    flips: int
    streak_status: str  # OK / failed
    streak_days: int  # consecutive attempted days with that status, ending at the latest
    first_attempt: date
    latest_duration_s: float | None
    median_duration_s: float | None
    latest_jobs: int | None
    median_jobs: float | None
    latest_error: str | None


class Unattempted(BaseModel):
    id: int
    name: str
    adapter: str
    last_attempt: date | None
    last_status: str | None


class MissingText(BaseModel):
    id: int
    name: str
    open_jobs: int
    without_text: int
    paused: str | None  # the reason in adapters/paused.yaml, if it is paused


class ScrapeHealth(BaseModel):
    generated_at: datetime
    timezone: str
    full_runs_only: bool
    window_days: int
    window_start: date
    latest_day: date | None
    days: list[Day]
    categories: dict[str, int]
    companies: list[CompanyHealth]
    with_adapter: int
    not_in_window: list[Unattempted]  # have an adapter but no attempt inside the window
    paused: int  # companies with an adapter that are switched off for now
    missing_text: list[MissingText]  # companies with open jobs that have no description


@dataclass
class _Rec:
    day: date
    status: str  # OK / FAILED / BLOCKED
    duration_s: float | None
    jobs: int | None
    jobs_new: int | None
    error: str | None
    finished_at: datetime
    run_id: int
    adapter: str | None
    attempts: int = 1

    @property
    def ok(self) -> bool:
        return self.status == "OK"


def _tz() -> ZoneInfo:
    name = (load_user_config().get("schedule") or {}).get("timezone") or "UTC"
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def _rank(sorted_vals: list[float], p: float) -> float:
    """Nearest-rank percentile: an actually observed value, never interpolated."""
    k = max(1, math.ceil(p / 100 * len(sorted_vals)))
    return sorted_vals[k - 1]


def _pct(vals: list[float]) -> Pct:
    if not vals:
        return Pct(n=0, mean=None, p50=None, p80=None, p90=None, p95=None, p99=None, max=None)
    v = sorted(vals)
    r = lambda x: round(x, 1)  # noqa: E731
    return Pct(n=len(v), mean=r(statistics.fmean(v)), p50=r(_rank(v, 50)), p80=r(_rank(v, 80)),
               p90=r(_rank(v, 90)),
               p95=r(_rank(v, 95)), p99=r(_rank(v, 99)), max=r(v[-1]))  # fmt: skip


def _transition(prev: _Rec | None, cur: _Rec) -> str:
    if prev is None:
        return "new_ok" if cur.ok else "new_failed"
    if prev.ok:
        return "stayed_ok" if cur.ok else "regressed"
    return "recovered" if cur.ok else "still_failing"


def _median(vals: list[float]) -> float | None:
    return round(statistics.median(vals), 1) if vals else None


def _missing_text_query() -> Select:
    """(company_id, open jobs, open jobs without a description), most without first.

    Counts from two indexes instead of reading every open job's text. SQLite picks the wrong
    index by itself, so it is named here. The '' must stay literal: with a bound parameter the
    partial index can't be used.
    """
    lacking = (
        select(Job.company_id, func.count().label("n"))
        .with_hint(Job, "INDEXED BY ix_jobs_missing_text", "sqlite")
        .where(
            Job.is_active.is_(True),
            func.coalesce(Job.description_text, literal_column("''")) == literal_column("''"),
        )
        .group_by(Job.company_id)
        .cte("lacking")
    )
    open_jobs = (
        select(func.count())
        .select_from(Job)
        .where(Job.is_active.is_(True), Job.company_id == lacking.c.company_id)
        .scalar_subquery()
    )
    return select(lacking.c.company_id, open_jobs, lacking.c.n).order_by(lacking.c.n.desc())


@router.get("/analytics/scrape", response_model=ScrapeHealth)
def scrape_health(
    days: int = Query(14, ge=1, le=120, description="Days shown in the daily series"),
    window: int = Query(7, ge=1, le=60, description="Days used for the per-company verdict"),
    full_runs_only: bool = Query(
        False, description="Only runs over all companies, or scheduled chunks/batches of them"
    ),
    session: Session = Depends(get_session),
) -> ScrapeHealth:
    tz = _tz()
    today = datetime.now(tz).date()

    q = select(
        CompanyRun.company_id, CompanyRun.status, CompanyRun.duration_s, CompanyRun.jobs,
        CompanyRun.jobs_new, CompanyRun.error, CompanyRun.finished_at, CompanyRun.run_id,
        CompanyRun.adapter, ScrapeRun.started_at.label("run_started_at"),
    ).join(ScrapeRun, ScrapeRun.id == CompanyRun.run_id).order_by(CompanyRun.finished_at)  # fmt: skip
    if full_runs_only:
        # a scheduled chunk (or an old batch) is a slice of the full daily scrape, so it counts
        q = q.where(
            or_(
                ScrapeRun.scope.is_(None),
                and_(
                    ScrapeRun.trigger == "schedule",
                    or_(ScrapeRun.scope.like("batch %"), ScrapeRun.scope.like("auto %")),
                ),
            )
        )

    # company -> day -> last attempt that day (rows arrive in time order)
    per: dict[int, dict[date, _Rec]] = defaultdict(dict)
    runs_per_day: dict[date, set[int]] = defaultdict(set)
    for r in session.execute(q):
        day = r.run_started_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).date()
        prev = per[r.company_id].get(day)
        per[r.company_id][day] = _Rec(
            day, r.status, r.duration_s, r.jobs, r.jobs_new, r.error, r.finished_at, r.run_id,
            r.adapter, attempts=(prev.attempts + 1) if prev else 1,
        )  # fmt: skip
        runs_per_day[day].add(r.run_id)

    series_days = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
    win_days = [today - timedelta(days=i) for i in range(window - 1, -1, -1)]
    win_start = win_days[0]

    # ---------------------------------------------------------------- daily series
    day_rows: dict[date, dict] = {
        d: {"recs": [], "trans": dict.fromkeys(TRANSITIONS, 0), "new": 0} for d in series_days
    }
    for recs in per.values():
        ordered = sorted(recs.values(), key=lambda x: x.day)
        prev = None
        for rec in ordered:
            if rec.day in day_rows:
                bucket = day_rows[rec.day]
                bucket["recs"].append(rec)
                t = _transition(prev, rec)
                bucket["trans"][t] += 1
                bucket["new"] += prev is None
            prev = rec

    out_days = []
    for d in series_days:
        b = day_rows[d]
        recs: list[_Rec] = b["recs"]
        out_days.append(Day(
            date=d, runs=len(runs_per_day.get(d, ())), attempted=len(recs),
            ok=sum(r.ok for r in recs), failed=sum(not r.ok for r in recs),
            blocked=sum(r.status == "BLOCKED" for r in recs), new_companies=b["new"],
            jobs_new=sum(r.jobs_new or 0 for r in recs), transitions=b["trans"],
            duration_ok=_pct([r.duration_s for r in recs if r.ok and r.duration_s is not None]),
            duration_failed=_pct([r.duration_s for r in recs if not r.ok and r.duration_s is not None]),
            duration_unknown=sum(r.duration_s is None for r in recs),
        ))  # fmt: skip

    # ---------------------------------------------------------------- per company (window)
    companies = {c.id: c for c in session.scalars(select(Company))}
    health: list[CompanyHealth] = []
    for cid, recs in per.items():
        ordered = sorted(recs.values(), key=lambda x: x.day)
        in_win = [r for r in ordered if r.day >= win_start]
        if not in_win or cid not in companies:
            continue
        before = [r for r in ordered if r.day < win_start]
        baseline = before[-1] if before else None
        latest = in_win[-1]
        seq = ([baseline] if baseline else []) + in_win
        flips = sum(a.ok != b.ok for a, b in zip(seq, seq[1:], strict=False))
        if len(seq) == 1:
            cat = "new"
        elif flips >= 2:
            cat = "flaky"
        elif all(r.ok for r in seq):
            cat = "healthy"
        elif not any(r.ok for r in seq):
            cat = "still_failing"
        else:
            cat = "recovered" if latest.ok else "regressed"

        streak = 0
        for r in reversed(ordered):
            if r.ok != latest.ok:
                break
            streak += 1

        # medians over earlier attempts (not the latest one), last BASELINE_DAYS
        earlier = [r for r in ordered[:-1] if r.day >= latest.day - timedelta(days=BASELINE_DAYS)]
        med_jobs = _median([r.jobs for r in earlier if r.ok and r.jobs is not None])
        med_dur = _median([r.duration_s for r in earlier if r.duration_s is not None])
        flags = ["added"] if baseline is None else []
        if (latest.ok and latest.jobs is not None and med_jobs is not None
                and med_jobs >= JOBS_DROP_MIN_BASELINE and latest.jobs < JOBS_DROP_RATIO * med_jobs):  # fmt: skip
            flags.append("jobs_drop")
        if (latest.duration_s is not None and med_dur is not None
                and latest.duration_s > SLOW_RATIO * med_dur
                and latest.duration_s - med_dur >= SLOW_MIN_S):  # fmt: skip
            flags.append("slow")

        by_day = {r.day: r for r in in_win}
        c = companies[cid]
        health.append(CompanyHealth(
            id=cid, name=c.name, adapter=latest.adapter or c.adapter_tag, category=cat, flags=flags,
            baseline_status=baseline.status if baseline else None, latest_status=latest.status,
            latest_at=latest.finished_at,
            history=[Cell(status=r.status, duration_s=r.duration_s, jobs=r.jobs, attempts=r.attempts)
                     if (r := by_day.get(d)) else None for d in win_days],
            ok_days=sum(r.ok for r in in_win), attempted_days=len(in_win), flips=flips,
            streak_status="OK" if latest.ok else "failed", streak_days=streak,
            first_attempt=ordered[0].day, latest_duration_s=latest.duration_s,
            median_duration_s=med_dur, latest_jobs=latest.jobs, median_jobs=med_jobs,
            latest_error=None if latest.ok else latest.error,
        ))  # fmt: skip
    order = {c: i for i, c in enumerate(CATEGORIES)}
    health.sort(
        key=lambda h: (
            order[h.category],
            -len([f for f in h.flags if f != "added"]),
            h.name.lower(),
        )
    )

    # ---------------------------------------------------------------- coverage gaps
    seen = {h.id for h in health}
    not_in_window, with_adapter, n_paused = [], 0, 0
    for c in sorted(companies.values(), key=lambda c: c.name.lower()):
        a = adapter_for(company_ref(c))
        if a is None:
            continue
        with_adapter += 1
        if c.name in paused():
            n_paused += 1
            continue
        if c.id in seen:
            continue
        last = max(per[c.id].values(), key=lambda r: r.finished_at) if per.get(c.id) else None
        not_in_window.append(Unattempted(id=c.id, name=c.name, adapter=a.name,
                                         last_attempt=last.day if last else None,
                                         last_status=last.status if last else None))  # fmt: skip

    missing = [
        MissingText(id=c.id, name=c.name, open_jobs=n, without_text=m, paused=paused().get(c.name))
        for cid, n, m in session.execute(_missing_text_query())
        if (c := companies.get(cid))
    ]

    latest_day = max((d.date for d in out_days if d.attempted), default=None)
    cats = dict.fromkeys(CATEGORIES, 0)
    for h in health:
        cats[h.category] += 1
    return ScrapeHealth(
        generated_at=utcnow(), timezone=str(tz), full_runs_only=full_runs_only,
        window_days=window, window_start=win_start, latest_day=latest_day, days=out_days,
        categories=cats, companies=health, with_adapter=with_adapter, not_in_window=not_in_window,
        paused=n_paused, missing_text=missing,
    )  # fmt: skip
