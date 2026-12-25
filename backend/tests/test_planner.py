"""Scheduler queue planning from run history (jobhunt/planner.py) and host cooldowns."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from jobhunt import planner
from jobhunt.adapters.workday import PAGING_RETRY_NOTE
from jobhunt.api import scheduler
from jobhunt.crawl import cooldowns
from jobhunt.db import SessionLocal
from jobhunt.models import Company, CompanyRun, ScrapeRun

NY = ZoneInfo("America/New_York")
NOW = datetime(2031, 6, 4, 13, 0, tzinfo=NY)  # far from real dates: other tests count today's runs
NOW_UTC = NOW.astimezone(UTC).replace(tzinfo=None)


def _seed():
    """Companies 'pl-*' with histories; returns nothing (names are fixed)."""
    h = timedelta(hours=1)
    with SessionLocal() as s:
        run = ScrapeRun(kind="scrape", trigger="schedule", started_at=NOW_UTC - 100 * h)
        s.add(run)
        s.flush()

        def co(name, *, last_ok_h=20.0, status="OK", platform="Greenhouse", token=None):
            c = Company(name=name, slug=name, detected_platform=platform,
                        board_token=token or name, status=status,
                        last_success_at=NOW_UTC - last_ok_h * h if last_ok_h else None)  # fmt: skip
            s.add(c)
            s.flush()
            return c

        def hist(c, *rows):  # rows: (hours ago, status, duration, error)
            for ago, st, dur, err in rows:
                s.add(CompanyRun(run_id=run.id, company_id=c.id, company_name=c.name,
                                 status=st, duration_s=dur, error=err, source="run",
                                 finished_at=NOW_UTC - ago * h))  # fmt: skip
                # one CompanyRun per (run, company): give each its own run
                run2 = ScrapeRun(kind="scrape", trigger="schedule", started_at=NOW_UTC - ago * h)
                s.add(run2)
                s.flush()
                s.query(CompanyRun).filter_by(run_id=run.id, company_id=c.id).update(
                    {"run_id": run2.id}
                )

        hist(co("pl-fast"), (20, "OK", 10, None))
        hist(co("pl-slow"), (20, "OK", 600, None))
        hist(co("pl-failed"), (20, "FAILED", 30, "ConnectTimeout"), (44, "OK", 30, None),
             )  # fmt: skip
        hist(co("pl-backoff", last_ok_h=200), (2, "FAILED", 5, "x"), (26, "FAILED", 5, "x"))
        hist(co("pl-done", last_ok_h=1), (1, "OK", 10, None))
        hist(co("pl-overdue-slow", last_ok_h=60), (60, "OK", 900, None))
        hist(co("pl-blocked", status="BLOCKED"), (30, "BLOCKED", 3, "HTTP 403"))
        hist(co("pl-wd", platform="Workday", token="cool.wd1.myworkdayjobs.com|cool|Site"),
             (20, "OK", 10, None))  # fmt: skip
        co("pl-new", last_ok_h=None)
        s.commit()


def test_plan_orders_by_history_and_skips():
    _seed()
    cooldowns.record("https://cool.wd1.myworkdayjobs.com/x", 0, now=NOW_UTC)
    due, skipped = planner.plan(NOW, NY)
    order = [p.name for p in due if p.name.startswith("pl-")]
    # overdue first (never scraped counts as overdue, then 60h stale), then fast, slow, failed
    assert order == ["pl-new", "pl-overdue-slow", "pl-fast", "pl-slow", "pl-failed"]
    why = {k.name: k.reason for k in skipped if k.name.startswith("pl-")}
    assert why["pl-done"] == "done today"
    assert "2 failures in a row" in why["pl-backoff"]
    assert why["pl-blocked"].startswith("BLOCKED; retried weekly")
    assert "cooling down" in why["pl-wd"]
    lanes = {p.name: p.lane for p in due if p.name.startswith("pl-")}
    assert lanes["pl-fast"] == "fast" and lanes["pl-slow"] == "slow"
    assert lanes["pl-overdue-slow"] == "slow" and lanes["pl-new"] == "fast"


def test_first_oracle_scrape_runs_in_the_slow_lane():
    ago = NOW_UTC - timedelta(hours=20)
    with SessionLocal() as s:
        for name, last_ok in (("ora-new", None), ("ora-known", ago)):
            s.add(Company(name=name, slug=name, detected_platform="Oracle HCM", status="OK",
                          board_token=f"{name}.fa.em2.oraclecloud.com|CX_1",
                          last_success_at=last_ok))  # fmt: skip
        s.commit()
    due, _ = planner.plan(NOW, NY)
    lanes = {p.name: p.lane for p in due if p.name.startswith("ora-")}
    assert lanes == {"ora-new": "slow", "ora-known": "fast"}
    # one customer's cooldown skips that customer only
    cooldowns.record("https://ora-new.fa.em2.oraclecloud.com/x", 0, now=NOW_UTC)
    due, skipped = planner.plan(NOW, NY)
    assert "ora-known" in {p.name for p in due}
    assert any(k.name == "ora-new" and "cooling down" in k.reason for k in skipped)


def test_next_chunk_fills_budget_and_always_takes_one():
    ps = [planner.Plan(f"c{i}", 0, est, 1.0, "") for i, est in enumerate([100, 200, 400, 50])]
    assert [p.name for p in planner.next_chunk(ps, 350, 25)] == ["c0", "c1"]
    assert [p.name for p in planner.next_chunk(ps[2:], 100, 25)] == ["c2"]  # one even if over
    assert len(planner.next_chunk(ps, 10_000, 2)) == 2


def test_partial_workday_can_retry_after_cooldown(monkeypatch):
    name = "planner-workday-resume"
    host = "myworkdayjobs.com"
    finished = NOW_UTC - timedelta(minutes=10)
    with SessionLocal() as s:
        c = Company(
            name=name,
            slug=name,
            detected_platform="Workday",
            status="OK",
            board_token=f"resume.wd1.{host}|resume|Careers",
            last_success_at=finished,
            last_note=PAGING_RETRY_NOTE,
        )
        run = ScrapeRun(kind="scrape", started_at=finished, trigger="schedule")
        s.add_all([c, run])
        s.flush()
        s.add(
            CompanyRun(
                run_id=run.id,
                company_id=c.id,
                company_name=c.name,
                status="OK",
                source="run",
                finished_at=finished,
                duration_s=9,
            )
        )
        s.commit()
    monkeypatch.setattr(cooldowns, "active", lambda now: {host: now + timedelta(minutes=20)})
    _, skipped = planner.plan(NOW, NY)
    assert any(s.name == name and "cooling down" in s.reason for s in skipped)
    monkeypatch.setattr(cooldowns, "active", lambda now: {})
    due, _ = planner.plan(NOW, NY)
    assert any(p.name == name and p.reason == "unfinished Workday pagination" for p in due)


def test_timeout_for():
    assert planner.timeout_for(None, 600, 10_800) == 10_800  # no history: the ceiling
    assert planner.timeout_for(30, 600, 10_800) == 600  # floor
    assert planner.timeout_for(1000, 600, 10_800) == 3000  # 3x usual


def test_cooldown_expires_and_keeps_the_later_time():
    t0 = datetime(2026, 12, 3, 12, 0)
    cooldowns.record("https://a.example.org/1", 60, now=t0)  # min 30 min
    cooldowns.record("https://b.a.example.org/2", 7200, now=t0)  # same key, later wins
    act = cooldowns.active(t0 + timedelta(minutes=40))
    assert act["example.org"] == t0 + timedelta(hours=2)
    assert "example.org" not in cooldowns.active(t0 + timedelta(hours=3))


def test_window_contains_and_next_start():
    w = scheduler.Window(tz=NY, start=time(9), end=time(18))
    day = datetime(2026, 12, 1, 12, 0, tzinfo=NY)
    assert w.contains(day) and not w.contains(day.replace(hour=18))
    assert w.next_start(day.replace(hour=7)) == day.replace(hour=9)
    assert w.next_start(day.replace(hour=19)) == day.replace(hour=9) + timedelta(days=1)
