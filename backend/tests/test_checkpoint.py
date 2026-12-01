"""Resumable scrape runs (checkpoint.py, launcher.recover) and the downstream change feed."""

import asyncio
import os
import subprocess
import sys
from argparse import Namespace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from jobhunt import checkpoint, scrape
from jobhunt.api import launcher
from jobhunt.db import SessionLocal
from jobhunt.main import app
from jobhunt.models import Company, CompanyRun, Job, ScrapeRun
from jobhunt.util import utcnow

client = TestClient(app)
pytestmark = pytest.mark.usefixtures("no_run_history")


def _dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def _companies(names):
    with SessionLocal() as s:
        for n in names:
            s.add(Company(name=n, slug=n.lower().replace(" ", "-")))
        s.commit()


def _args(names, **kw):
    return Namespace(company=names, adapter=None, concurrency=1, cache_ttl=0, trigger="test",
                     exact=True, scope=None, batch=None, resume=None, **kw)  # fmt: skip


def test_failed_run_resumes_with_only_unfinished_companies(monkeypatch):
    names = ["Ckpt A", "Ckpt B", "Ckpt C"]
    _companies(names)
    calls: list[str] = []
    broken = {"Ckpt B"}

    async def fake_run_company(client, c, run_id, live_progress=None, timeout_s=None):
        live_progress.start(c.name, "greenhouse", "Greenhouse")
        calls.append(c.name)
        if c.name in broken:
            raise RuntimeError("process died here")
        return {"company_name": c.name, "company_id": c.id, "adapter": "greenhouse",
                "status": "OK", "jobs_returned": 3, "new": 3, "updated": 0, "closed": 0,
                "duration_s": 0.1, "checked_at": utcnow().isoformat()}  # fmt: skip

    monkeypatch.setattr(scrape, "run_company", fake_run_company)
    with pytest.raises(RuntimeError):
        asyncio.run(scrape.run(_args(names)))
    with SessionLocal() as s:
        run = s.scalars(select(ScrapeRun).order_by(ScrapeRun.id.desc())).first()
        run_id = run.id
        assert run.status == "failed" and len(run.planned) == 3
        done_before = checkpoint.done_company_ids(s, run_id)
        done_names = {c.name for c in s.scalars(select(Company).where(Company.id.in_(done_before)))}
        assert "Ckpt A" in done_names and "Ckpt B" not in done_names  # checkpointed before crash
        assert run.companies_ok == len(done_before)

    broken.clear()
    calls.clear()
    resume_args = _args(None)
    resume_args.resume = run_id
    asyncio.run(scrape.run(resume_args))
    assert sorted(calls) == sorted(set(names) - done_names)  # finished ones are not redone
    with SessionLocal() as s:
        run = s.get(ScrapeRun, run_id)
        assert (run.status, run.resume_count, run.companies_ok, run.jobs_new) == ("done", 1, 3, 9)
        rows = s.scalars(select(CompanyRun).where(CompanyRun.run_id == run_id)).all()
        assert sorted(r.company_name for r in rows) == names
    # a finished run can't be resumed
    with pytest.raises(checkpoint.NotResumable):
        checkpoint.claim(run_id)


def test_liveness_uses_pid_on_this_host_and_heartbeat_elsewhere():
    now = utcnow()
    me = checkpoint.this_host()
    mk = lambda **kw: ScrapeRun(kind="scrape", trigger="t", status="running",  # noqa: E731
                                started_at=now - timedelta(hours=5), **kw)  # fmt: skip
    # this machine: a live scrape worker pid decides, even with an old heartbeat (laptop asleep)
    worker = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)", "jobhunt.scrape"]
    )
    try:
        assert checkpoint.is_alive(
            mk(host=me, pid=worker.pid, heartbeat_at=now - timedelta(hours=3))
        )
    finally:
        worker.kill()
    # a reused pid that belongs to some other program is not our worker
    assert not checkpoint.is_alive(mk(host=me, pid=os.getpid(), heartbeat_at=now))
    assert not checkpoint.is_alive(mk(host=me, pid=_dead_pid(), heartbeat_at=now))
    # another machine: only the heartbeat can tell
    assert checkpoint.is_alive(mk(host="other", pid=1, heartbeat_at=now))
    assert not checkpoint.is_alive(mk(host="other", pid=1, heartbeat_at=now - timedelta(hours=1)))


class FakeProc:
    pid = 4243

    def __init__(self, cmd, **kw):
        FakeProc.cmd = cmd

    def poll(self):
        return None


def test_recover_marks_dead_runs_and_relaunches_them(monkeypatch):
    dead_pid = _dead_pid()  # before Popen is faked
    monkeypatch.setattr(launcher.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(launcher, "_procs", {})
    _companies(["Ckpt D"])
    with SessionLocal() as s:
        cid = s.scalar(select(Company.id).where(Company.name == "Ckpt D"))
        dead = ScrapeRun(kind="scrape", trigger="schedule", scope="auto fast: 1 companies",
                         status="running", started_at=utcnow(), planned=[cid],
                         options={"concurrency": 3}, host=checkpoint.this_host(),
                         pid=dead_pid, heartbeat_at=utcnow())  # fmt: skip
        old = ScrapeRun(kind="scrape", trigger="cli", status="interrupted", planned=[cid],
                        started_at=utcnow() - timedelta(days=5))  # fmt: skip
        s.add_all([dead, old])
        s.commit()
        resumed = launcher.recover(s)
        assert resumed == [dead.id]  # the 5-day-old one is left to the planner
        s.refresh(dead)
        assert dead.status == "running" and dead.pid == FakeProc.pid
        assert FakeProc.cmd[-2:] == ["--resume", str(dead.id)]
        assert FakeProc.cmd[FakeProc.cmd.index("--concurrency") + 1] == "3"
        assert "fast" in launcher._procs  # keeps its scheduler lane
        dead.status = old.status = "done"  # don't leave a 'running' row for other tests
        s.commit()


def test_cancel_and_resume_endpoints(monkeypatch):
    monkeypatch.setattr(launcher.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(launcher, "_procs", {})
    with SessionLocal() as s:
        r = ScrapeRun(kind="scrape", trigger="api", status="interrupted", started_at=utcnow(),
                      planned=[1])  # fmt: skip
        s.add(r)
        s.commit()
        rid = r.id
    assert client.post(f"/runs/{rid}/cancel").json()["status"] == "cancelled"
    assert client.post(f"/runs/{rid}/resume").status_code == 409  # cancelled = never resumed
    assert client.post("/runs/987654/cancel").status_code == 404


def test_job_feed_pages_by_change_and_holds_back_fresh_rows():
    _companies(["Feed Co"])
    t0 = utcnow() - timedelta(hours=2)
    with SessionLocal() as s:
        cid = s.scalar(select(Company.id).where(Company.name == "Feed Co"))
        for i in range(5):
            s.add(Job(company_id=cid, company_name="Feed Co", job_id=f"f{i}", role_title=f"R{i}",
                      first_seen_at=t0, last_seen_at=t0, is_active=i != 4,
                      updated_at=t0 + timedelta(minutes=i % 3)))  # fmt: skip
        s.add(Job(company_id=cid, company_name="Feed Co", job_id="fresh", first_seen_at=t0,
                  last_seen_at=t0, updated_at=utcnow()))  # fmt: skip
        s.commit()
    since = (t0 - timedelta(seconds=1)).isoformat()
    seen, cursor = [], None
    while True:
        params = {"limit": 2, "include_description": False}
        params.update({"cursor": cursor} if cursor else {"since": since})
        body = client.get("/feed/jobs", params=params).json()
        seen += [j["job_id"] for j in body["items"] if j["company_name"] == "Feed Co"]
        cursor = body["next_cursor"]
        if not body["has_more"]:
            break
    assert sorted(seen) == ["f0", "f1", "f2", "f3", "f4"]  # 'fresh' is still settling
    assert len(seen) == len(set(seen))  # ties on updated_at are broken by id, no repeats
    # caught up: the same cursor returns nothing new
    again = client.get("/feed/jobs", params={"cursor": cursor}).json()
    assert [j for j in again["items"] if j["company_name"] == "Feed Co"] == []
    assert client.get("/feed/jobs", params={"cursor": "garbage"}).status_code == 422
