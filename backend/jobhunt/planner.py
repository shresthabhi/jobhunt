"""Decide which companies the scheduler scrapes next, from their run history (company_runs).

Companies are split into two lanes that run side by side: 'slow' (typical run >= SLOW_S, or a
SLOW_ADAPTERS platform such as Workday, or a first scrape on SLOW_FIRST_RUN) and 'fast' (the rest). Each scheduled scrape is a short chunk (about `chunk_minutes` of estimated work); when it ends the
next chunk is planned from fresh stats, so nothing waits for a fixed slot. Order:

  group 0  fast and healthy (last run OK, typical run < SLOW_S)      first, back to back
  group 1  slow but healthy                                          mid-day
  group 2  failed last time (timeout, 429, 5xx...)                   late, after hosts recover
  skipped  no adapter, paused (adapters/paused.yaml), host cooling down after a 429, in failure backoff, done today, or
           BLOCKED (bot wall / 403) and tried within the last BLOCKED_RETRY_DAYS

Starvation guard: a company not scraped successfully for > STALE_H hours moves up one group, and
for > OVERDUE_H hours it goes ahead of everything. Within a group the stalest goes first.
Failure backoff: after FAILS_BEFORE_BACKOFF consecutive failures a company waits 1, 2, 4... days
(at most MAX_BACKOFF_DAYS) between attempts. A company is tried at most MAX_ATTEMPTS_PER_DAY times
a day. Two kinds of failure say nothing about the company and don't lead to long waits:
  429 / bot check   the shared host refused us; the host cooldown decides when to try again, and
                    companies not tried yet today go first
  can't connect     usually a vendor outage: tried daily, so it is picked up when service returns
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from jobhunt.adapters.registry import adapter_for
from jobhunt.adapters.runner import company_ref, paused
from jobhunt.adapters.workday import BOT_CHECK, PAGING_RETRY_NOTE
from jobhunt.crawl import cooldowns
from jobhunt.db import SessionLocal
from jobhunt.models import Company, CompanyRun

HISTORY = 5  # runs per company used for the stats
SLOW_S = 120.0  # typical duration above this = slow group / slow lane
# Adapters that are slow by nature (rate-limited shared host, browser): always the slow lane, so
# they run beside the fast companies instead of holding them up.
SLOW_ADAPTERS = {"workday", "generic_browser", "smartrecruiters", "turbohire"}
# Slow lane until the first success: the first scrape fetches every job's detail page, and big
# employers here have thousands. Later runs skip the details already stored and are quick.
SLOW_FIRST_RUN = {"oracle_hcm"}
LANES = ("fast", "slow")
DEFAULT_EST_S = 60.0  # never run: assume this
FAILED_EST_CAP_S = 600.0  # estimate cap for a company with no successful run
STALE_H = 24
OVERDUE_H = 48
FAILS_BEFORE_BACKOFF = 2
MAX_BACKOFF_DAYS = 7
MAX_ATTEMPTS_PER_DAY = 2
MAX_BOT_CHECKS_PER_DAY = 6  # per company; each host-wide round is a handful of requests
BLOCKED_RETRY_DAYS = 7  # a 403 can be temporary: look again weekly


@dataclass
class Plan:
    name: str
    group: int  # -1 overdue, 0 fast, 1 slow, 2 failed last time
    est_s: float  # expected duration
    stale_h: float  # hours since last success (large if never)
    reason: str
    lane: str = "fast"  # 'slow': runs in its own queue beside the fast one
    refused: int = 0  # bot checks today: the others get their turn first

    @property
    def key(self) -> tuple:
        return (self.group, self.refused, -self.stale_h, self.name)


@dataclass
class Skip:
    name: str
    reason: str


def _bot_check(r: CompanyRun) -> bool:
    return r.status != "OK" and BOT_CHECK in (r.error or "")


def _host_refused(r: CompanyRun) -> bool:
    return r.status != "OK" and (_bot_check(r) or "HTTP 429" in (r.error or ""))


def _cannot_connect(r: CompanyRun) -> bool:
    return (r.error or "").startswith(("ConnectTimeout", "ConnectError"))


def _hosts(c: Company, last_error: str | None) -> set[str]:
    """Rate-limit keys this company is likely to hit (for host cooldowns)."""
    ref = company_ref(c)
    urls = [ref.api_endpoint, ref.careers_url]
    if ref.board_token and "|" in ref.board_token:  # Workday "host|tenant|site"
        urls.append("https://" + ref.board_token.split("|")[0])
    if last_error:
        urls += [w for w in last_error.split() if w.startswith("http")]
    return {cooldowns.key(u) for u in urls if u}


def plan(now: datetime, tz: ZoneInfo) -> tuple[list[Plan], list[Skip]]:
    """(due companies in run order, skipped companies with the reason). `now` is tz-aware."""
    day_start = datetime.combine(now.astimezone(tz).date(), time(0), tz)
    day_start_utc = day_start.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    now_utc = now.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    cooling = cooldowns.active(now_utc)
    with SessionLocal() as s:
        companies = list(s.scalars(select(Company).order_by(Company.name)))
        runs: dict[int, list[CompanyRun]] = {}
        for r in s.scalars(select(CompanyRun).order_by(CompanyRun.finished_at.desc())):
            lst = runs.setdefault(r.company_id, [])
            if len(lst) < max(HISTORY, MAX_ATTEMPTS_PER_DAY + FAILS_BEFORE_BACKOFF + 8):
                lst.append(r)
        s.expunge_all()

    due: list[Plan] = []
    skipped: list[Skip] = []
    for c in companies:
        adapter = adapter_for(company_ref(c))
        if adapter is None:
            continue  # nothing to run (discovery status stays as it is)
        if why := paused().get(c.name):
            skipped.append(Skip(c.name, f"paused: {why}"))
            continue
        hist = [r for r in runs.get(c.id, []) if r.status != "NO_ADAPTER"]
        if c.status == "BLOCKED":
            last = hist[0].finished_at if hist else c.last_run_at
            if last and last + timedelta(days=BLOCKED_RETRY_DAYS) > now_utc:
                skipped.append(Skip(c.name, f"BLOCKED; retried weekly ({c.error or ''})"[:200]))
                continue
        today = [r for r in hist if r.finished_at >= day_start_utc]
        note = c.last_note or ""
        retry_paging = adapter.name == "workday" and (
            PAGING_RETRY_NOTE in note or "stopped paging at " in note
        )
        if not retry_paging and any(r.status == "OK" for r in today):
            skipped.append(Skip(c.name, "done today"))
            continue
        refused = sum(_bot_check(r) for r in today)
        if refused >= MAX_BOT_CHECKS_PER_DAY:
            skipped.append(Skip(c.name, f"bot check {refused} times today"))
            continue
        if len(today) - refused >= MAX_ATTEMPTS_PER_DAY:
            reason = "attempted" if retry_paging else "failed"
            skipped.append(Skip(c.name, f"{reason} {len(today)} times today"))
            continue
        fails = 0
        for r in hist:
            if r.status == "OK":
                break
            fails += not _host_refused(r)
        if fails >= FAILS_BEFORE_BACKOFF and not _host_refused(hist[0]):
            wait = timedelta(days=min(2 ** (fails - FAILS_BEFORE_BACKOFF), MAX_BACKOFF_DAYS))
            if _cannot_connect(hist[0]):
                wait = min(wait, timedelta(days=1))
            if hist[0].finished_at + wait > now_utc:
                skipped.append(Skip(c.name, f"{fails} failures in a row; next try after "
                                            f"{(hist[0].finished_at + wait):%Y-%m-%d %H:%M} UTC"))  # fmt: skip
                continue
        last_error = hist[0].error if hist else None
        hot = _hosts(c, last_error) & set(cooling)
        if hot:
            h = sorted(hot)[0]
            skipped.append(Skip(c.name, f"{h} cooling down until {cooling[h]:%H:%M} UTC"))
            continue
        est = estimate(hist)
        last_ok = c.last_success_at
        stale_h = (now_utc - last_ok).total_seconds() / 3600 if last_ok else 10_000.0
        if retry_paging:
            group, reason = 2, "unfinished Workday pagination"
        elif hist and hist[0].status != "OK":
            group, reason = 2, f"failed last time ({hist[0].status})"
        elif est >= SLOW_S:
            group, reason = 1, f"slow (~{est:.0f}s)"
        else:
            group, reason = 0, f"fast (~{est:.0f}s)" if hist else "never run"
        if stale_h > OVERDUE_H:
            group, reason = -1, f"overdue ({reason}; no success for {stale_h:.0f}h)"
        elif stale_h > STALE_H and group > 0:
            group, reason = group - 1, f"{reason}; stale {stale_h:.0f}h"
        first_run = last_ok is None and adapter.name in SLOW_FIRST_RUN
        slow = est >= SLOW_S or adapter.name in SLOW_ADAPTERS or first_run
        lane = "slow" if slow else "fast"
        due.append(Plan(c.name, group, est, stale_h, reason, lane, refused))
    due.sort(key=lambda p: p.key)
    return due, skipped


def estimate(hist: list[CompanyRun]) -> float:
    """Typical duration: median of recent successful runs. Failed runs (timeouts, 429 back-off)
    say little about a normal run, so without a success their median counts at most
    FAILED_EST_CAP_S."""
    ok = [r.duration_s for r in hist if r.status == "OK" and r.duration_s][:HISTORY]
    if ok:
        return statistics.median(ok)
    other = [r.duration_s for r in hist[:HISTORY] if r.duration_s]
    return min(statistics.median(other), FAILED_EST_CAP_S) if other else DEFAULT_EST_S


def next_chunk(
    due: list[Plan], budget_s: float, max_companies: int, lane: str | None = None
) -> list[Plan]:
    """The next companies in order (of `lane`, if given) until their estimated time fills
    `budget_s` (at least one)."""
    if lane:
        due = [p for p in due if p.lane == lane]
    out: list[Plan] = []
    total = 0.0
    for p in due:
        if out and (total + p.est_s > budget_s or len(out) >= max_companies):
            break
        out.append(p)
        total += p.est_s
    return out


def timeout_for(est_s: float | None, floor_s: float, ceiling_s: float, timeouts: int = 0) -> float:
    """Per-company time limit: 3x its typical duration, within [floor, ceiling]. Doubled for each
    run in a row that hit the limit: a board with a backlog (many new jobs, expired cache) needs
    longer than usual once, and a fixed limit would stop it at the same place every time."""
    if not est_s:
        return ceiling_s
    return min(max(3 * est_s, floor_s) * 2**timeouts, ceiling_s)
