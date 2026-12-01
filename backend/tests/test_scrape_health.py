"""Scrape-health analytics: company_runs history, verdicts, transitions, percentiles, backfill."""

import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from jobhunt import live, run_history
from jobhunt.api.scrape_health import _pct, _tz
from jobhunt.db import SessionLocal
from jobhunt.main import app
from jobhunt.models import Company, CompanyRun, ScrapeRun

client = TestClient(app)
UTC = ZoneInfo("UTC")

# company -> statuses on days -3, -2, -1, 0 (None = not attempted); jobs on OK days
PLAN = {
    "SH Healthy": ["OK", "OK", "OK", "OK"],
    "SH Regressed": ["OK", "OK", "OK", "FAILED"],
    "SH Recovered": ["FAILED", "BLOCKED", None, "OK"],
    "SH Flaky": ["OK", "FAILED", "OK", "FAILED"],
    "SH Dead": ["FAILED", "FAILED", "FAILED", "BLOCKED"],
    "SH Brand New": [None, None, None, "OK"],
    "SH Dropper": ["OK", "OK", "OK", "OK"],
}


def _utc_noon(days_ago: int) -> datetime:
    tz = _tz()
    d = datetime.now(tz).date() - timedelta(days=days_ago)
    return datetime.combine(d, time(12), tz).astimezone(UTC).replace(tzinfo=None)


@pytest.fixture(scope="module")
def history():
    with SessionLocal() as s:
        cos = {n: Company(name=n, slug=n.lower().replace(" ", "-"), adapter_tag="greenhouse")
               for n in PLAN}  # fmt: skip
        s.add_all(cos.values())
        s.flush()
        for i, days_ago in enumerate([3, 2, 1, 0]):
            started = _utc_noon(days_ago)
            run = ScrapeRun(kind="scrape", trigger="test", started_at=started, status="done")
            s.add(run)
            s.flush()
            for name, plan in PLAN.items():
                st = plan[i]
                if st is None:
                    continue
                jobs = (
                    (2 if (name == "SH Dropper" and days_ago == 0) else 40) if st == "OK" else None
                )
                dur = 500.0 if (name == "SH Healthy" and days_ago == 0) else 10.0
                s.add(CompanyRun(
                    run_id=run.id, company_id=cos[name].id, company_name=name, status=st,
                    jobs=jobs, jobs_new=1 if st == "OK" else None, duration_s=dur,
                    started_at=started, finished_at=started + timedelta(seconds=dur), source="run",
                ))  # fmt: skip
        s.commit()
    return client.get("/analytics/scrape", params={"window": 7}).json()


def _co(data, name):
    return next(c for c in data["companies"] if c["name"] == name)


def test_categories(history):
    assert _co(history, "SH Healthy")["category"] == "healthy"
    assert _co(history, "SH Regressed")["category"] == "regressed"
    assert _co(history, "SH Recovered")["category"] == "recovered"
    assert _co(history, "SH Flaky")["category"] == "flaky"
    assert _co(history, "SH Dead")["category"] == "still_failing"
    new = _co(history, "SH Brand New")
    assert new["category"] == "new" and "added" in new["flags"]


def test_history_strip_and_streak(history):
    reg = _co(history, "SH Regressed")
    assert [c and c["status"] for c in reg["history"][-4:]] == ["OK", "OK", "OK", "FAILED"]
    assert reg["history"][0] is None  # 7-day window, 4 days of data
    assert reg["streak_status"] == "failed" and reg["streak_days"] == 1
    dead = _co(history, "SH Dead")
    assert dead["streak_days"] == 4 and dead["ok_days"] == 0
    rec = _co(history, "SH Recovered")
    assert rec["attempted_days"] == 3 and rec["history"][-2] is None


def test_flags(history):
    assert "jobs_drop" in _co(history, "SH Dropper")["flags"]  # 2 jobs vs median 40
    assert "slow" in _co(history, "SH Healthy")["flags"]  # 500 s vs median 10 s
    assert _co(history, "SH Regressed")["flags"] == ["added"]  # all test data is < 7 days old


def test_daily_transitions(history):
    today = history["days"][-1]
    # other test modules add no company_runs, so today's counts are exactly this plan
    assert today["transitions"]["stayed_ok"] == 2  # Healthy, Dropper
    assert today["transitions"]["regressed"] == 2  # Regressed, Flaky
    assert today["transitions"]["recovered"] == 1
    assert today["transitions"]["still_failing"] == 1
    assert today["transitions"]["new_ok"] == 1
    assert today["new_companies"] == 1
    assert today["attempted"] == 7 and today["ok"] == 4 and today["blocked"] == 1
    assert today["duration_ok"]["n"] == 4 and today["duration_ok"]["max"] == 500.0


def test_percentiles_are_observed_values():
    p = _pct([float(x) for x in range(1, 101)])
    assert (p.p50, p.p80, p.p90, p.p95, p.p99, p.max) == (50, 80, 90, 95, 99, 100)
    small = _pct([1.0, 2.0, 30.0])
    assert small.p99 == 30.0 and small.p50 == 2.0
    assert _pct([]).n == 0 and _pct([]).p90 is None


def test_full_runs_only_excludes_scoped_runs(history):
    data = client.get("/analytics/scrape", params={"full_runs_only": True}).json()
    assert data["full_runs_only"] is True
    assert any(c["name"] == "SH Healthy" for c in data["companies"])  # test runs have scope=None


def test_backfill_from_snapshot():
    with SessionLocal() as s:
        c = Company(name="SH Snapshot Co", slug="sh-snapshot-co", adapter_tag="lever")
        run = ScrapeRun(kind="scrape", trigger="test", started_at=_utc_noon(1), status="done")
        s.add_all([c, run])
        s.commit()
        run_id = run.id
    snap = {
        "phase": "done", "updated_at": "2026-11-28T12:00:00+00:00",
        "done": [
            {"company": "SH Snapshot Co", "adapter": "lever", "status": "OK", "jobs": 7,
             "new": 2, "closed": 0, "duration_s": 12.5, "requests": 3,
             "finished_at": "2026-11-28T12:00:00+00:00"},
            {"company": "Not A Company", "status": "OK", "finished_at": "2026-11-28T12:00:00+00:00"},
            {"company": "SH Snapshot Co", "status": "NO_ADAPTER", "finished_at": "2026-11-28T12:00:00+00:00"},
        ],
    }  # fmt: skip
    path = live.snapshot_path(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snap))
    with SessionLocal() as s:
        added = run_history.backfill(s)
        assert added[run_id] == 1
        row = s.query(CompanyRun).filter_by(run_id=run_id).one()
        assert (row.status, row.jobs, row.duration_s, row.requests, row.source) == (
            "OK",
            7,
            12.5,
            3,
            "snapshot",
        )
        assert row.started_at == row.finished_at - timedelta(seconds=12.5)
        # idempotent: a second pass adds nothing for this run
        assert run_id not in run_history.backfill(s)


def test_rows_from_results_skips_unattempted():
    rows = run_history.rows_from_results(1, [
        {"company_name": "A", "company_id": 1, "status": "OK", "jobs_returned": 3, "new": 1,
         "closed": 0, "duration_s": 2.0, "checked_at": "2026-11-29T01:00:00", "requests": 4},
        {"company_name": "B", "company_id": 2, "status": "NO_ADAPTER"},
        {"company_name": "C", "company_id": 3, "status": "FAILED", "error": "x" * 900,
         "duration_s": 1.0, "checked_at": "2026-11-29T01:00:00"},
    ])  # fmt: skip
    assert [r.company_name for r in rows] == ["A", "C"]
    assert rows[0].finished_at - rows[0].started_at == timedelta(seconds=2)
    assert len(rows[1].error) == 500
