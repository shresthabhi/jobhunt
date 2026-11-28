"""Live scrape progress: snapshot written while running, hooks report requests, log fallback."""

import asyncio
import json
from argparse import Namespace
from datetime import datetime, timedelta

from jobhunt import live, scrape
from jobhunt.crawl import progress
from jobhunt.db import SessionLocal
from jobhunt.models import Company, ScrapeRun
from jobhunt.settings import get_settings
from jobhunt.util import utcnow


def test_progress_hooks_are_noops_outside_a_scrape():
    assert progress.CURRENT.get() is None
    progress.request_sent("https://x/1")  # must not raise
    progress.note("anything")


def test_snapshot_tracks_running_and_finished_companies(monkeypatch):
    names = ["LiveCo A", "LiveCo B", "LiveCo C"]
    with SessionLocal() as s:
        for n in names:
            s.add(Company(name=n, slug=n.lower().replace(" ", "-")))
        s.commit()
    seen_mid_run = {}

    async def fake_run_company(client, c, run_id, live_progress=None):
        live_progress.start(c.name, "greenhouse", "Greenhouse")
        progress.request_sent(f"https://boards.example/{c.name}")
        progress.response(f"https://boards.example/{c.name}", 429)
        progress.note("HTTP 429: backing off 30s (retry 1/3)")
        await asyncio.sleep(0.05)
        if c.name == "LiveCo B":  # look at the snapshot while companies are in flight
            live_progress.flush()
            seen_mid_run.update(live.read_snapshot(run_id))
            return {"company_name": c.name, "adapter": "greenhouse", "status": "FAILED",
                    "jobs_returned": None, "error": "AdapterError: HTTP 500"}  # fmt: skip
        return {"company_name": c.name, "adapter": "greenhouse", "status": "OK", "jobs_returned": 5,
                "new": 2, "updated": 1, "unchanged": 2, "closed": 0, "duration_s": 0.1}  # fmt: skip

    monkeypatch.setattr(scrape, "run_company", fake_run_company)
    monkeypatch.setattr(scrape, "save", lambda rows, run_id: None)
    args = Namespace(
        company=names, adapter=None, concurrency=3, cache_ttl=0, trigger="test", exact=True
    )
    rows = asyncio.run(scrape.run(args))
    assert len(rows) == 3

    # mid-run: companies in flight with their request count, status and back-off note
    running = seen_mid_run["running"]
    assert seen_mid_run["phase"] == "scraping" and seen_mid_run["stale"] is False
    entry = next(iter(running.values()))
    assert entry["requests"] == 1 and entry["last_status"] == 429
    assert entry["activity"].startswith("HTTP 429")

    with SessionLocal() as s:
        run_id = s.query(ScrapeRun).order_by(ScrapeRun.id.desc()).first().id
    snap = live.read_snapshot(run_id)
    assert snap["phase"] == "done" and snap["running"] == {} and snap["finished_at"]
    by = {d["company"]: d for d in snap["done"]}
    assert by["LiveCo A"]["new"] == 2 and by["LiveCo A"]["unchanged"] == 2
    assert by["LiveCo B"]["status"] == "FAILED" and "500" in by["LiveCo B"]["error"]
    assert by["LiveCo A"]["requests"] == 1


def test_stale_snapshot_is_flagged(tmp_path):
    p = live.snapshot_path(999_999)
    p.parent.mkdir(parents=True, exist_ok=True)
    old = (datetime.now().astimezone() - timedelta(minutes=5)).isoformat()
    p.write_text(json.dumps({"run_id": 999_999, "phase": "scraping", "updated_at": old,
                             "running": {}, "done": [], "total": 1}))  # fmt: skip
    assert live.read_snapshot(999_999)["stale"] is True
    p.unlink()


def test_log_fallback_matches_lines_to_the_run_by_time():
    log = get_settings().data_dir / "scrape" / "scrape.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    start = utcnow().replace(microsecond=0)
    local = lambda dt: dt.replace(tzinfo=__import__("datetime").UTC).astimezone()  # noqa: E731
    fmt = lambda dt, i, name, status, rest: (  # noqa: E731
        f"{local(dt):%Y-%m-%d %H:%M:%S},123 INFO jobhunt.scrape: [{i}/2] {name:<34} "
        f"{'greenhouse':<15} {status:<10} {rest}"
    )
    log.write_text("\n".join([
        fmt(start - timedelta(hours=1), 1, "Earlier Run Co", "OK", "3 jobs (+3 new, -0 closed) "),
        fmt(start + timedelta(seconds=5), 1, "Acme", "OK", "10 jobs (+4 new, -1 closed) "),
        fmt(start + timedelta(seconds=9), 2, "Beta", "FAILED", "AdapterError: HTTP 429 from x"),
    ]) + "\n")  # fmt: skip
    st = live.from_log(1, start, None)
    assert [d["company"] for d in st["done"]] == ["Acme", "Beta"] and st["total"] == 2
    assert (st["done"][0]["jobs"], st["done"][0]["new"], st["done"][0]["closed"]) == (10, 4, 1)
    assert st["done"][1]["error"].startswith("AdapterError")
    log.unlink()


def test_live_endpoint_reports_latest_run():
    from fastapi.testclient import TestClient

    from jobhunt.main import app

    body = TestClient(app).get("/scrape/live").json()
    assert body["run"] is not None and body["source"] in ("live", "log", "none")
    assert TestClient(app).get("/scrape/live", params={"run_id": 987654}).status_code == 404
