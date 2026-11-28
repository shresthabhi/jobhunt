"""Phase 4 API: search/filters, detail, tracking, files, export, companies, runs, scrape, saved searches."""

import csv
import io
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from jobhunt.api import launcher, scheduler
from jobhunt.api.query import parse_search
from jobhunt.db import SessionLocal
from jobhunt.main import app
from jobhunt.models import Company, Job, NewJobEvent, ScrapeRun
from jobhunt.settings import get_settings
from jobhunt.util import utcnow

client = TestClient(app)
CO = "ApiCo Testing"


def _job(cid, jid, title, **kw):
    now = utcnow()
    return Job(company_id=cid, company_name=CO, job_id=jid, role_title=title,
               first_seen_at=kw.pop("first_seen_at", now), last_seen_at=now, **kw)  # fmt: skip


@pytest.fixture(scope="module")
def data():
    today = date.today()
    with SessionLocal() as s:
        c = Company(name=CO, slug="apico-testing", status="OK", adapter_tag="greenhouse")
        s.add(c)
        s.flush()
        old = utcnow() - timedelta(days=10)
        jobs = {
            "py": _job(c.id, "1", "Senior Python Backend Engineer", city="Bengaluru",
                       country="India", workplace_type="hybrid", posted_date=today,
                       experience_min_years=5, experience_max_years=8,
                       description_text="Build APIs in Python and Kubernetes.",
                       description_html="<p>Build APIs</p>", files_dir="jobs/apico/1",
                       first_seen_at=old),
            "de": _job(c.id, "2", "Data Engineer", city="Pune", country="India",
                       posted_date=today - timedelta(days=20),
                       description_text="Spark pipelines, some Python.", first_seen_at=old),
            "sales": _job(c.id, "3", "Enterprise Sales Manager", city=None, country=None,
                          location_raw="Remote - APAC", workplace_type="remote",
                          description_text="Sell things.", salary_raw="₹20L"),
            "closed": _job(c.id, "4", "Python Developer (closed)", country="India",
                           is_active=False, description_text="Python."),
            "us": _job(c.id, "5", "ML Engineer", city="Seattle", country="United States",
                       experience_min_years=1, experience_max_years=3,
                       description_text="Machine learning models."),
        }  # fmt: skip
        s.add_all(jobs.values())
        run = ScrapeRun(kind="scrape", trigger="test", started_at=utcnow(), status="done")
        s.add(run)
        s.flush()
        s.add(NewJobEvent(run_id=run.id, job_pk=jobs["sales"].id, created_at=utcnow()))
        s.commit()
        ids = {k: v.id for k, v in jobs.items()}
    folder = get_settings().data_dir / "jobs" / "apico" / "1"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "description.html").write_text("<script>alert(1)</script><p>Build APIs</p>")
    (folder / "job.json").write_text('{"job_id": "1"}')
    return {"ids": ids, "company_id": c.id, "run_id": run.id}


def search(**params):
    r = client.get("/jobs", params={"company": CO, **params})
    assert r.status_code == 200, r.text
    return r.json()


def titles(body):
    return {j["role_title"] for j in body["items"]}


# ---------------------------------------------------------------- search parsing


def test_parse_search_quotes_every_term():
    assert parse_search('python "data engineer" -sales') == (
        '"python"* "data engineer"',
        ["sales"],
    )
    assert parse_search("java OR kotlin") == ('"java"* OR "kotlin"*', [])
    assert parse_search('OR ) ( * "') == (None, [])  # FTS syntax can't leak through
    assert parse_search("c++") == ('"c++"', [])


# ---------------------------------------------------------------- /jobs


def test_default_lists_active_only_and_paginates(data):
    body = search()
    assert body["total"] == 4 and "Python Developer (closed)" not in titles(body)
    assert search(include_closed=True)["total"] == 5
    p = search(page_size=3, page=2)
    assert len(p["items"]) == 1 and p["page"] == 2


def test_full_text_search_ranks_title_hits_and_returns_snippets(data):
    body = search(q="python")
    assert [j["role_title"] for j in body["items"]][0] == "Senior Python Backend Engineer"
    assert titles(body) == {"Senior Python Backend Engineer", "Data Engineer"}
    hit = next(j for j in body["items"] if j["role_title"] == "Data Engineer")
    assert "⟦Python⟧" in hit["snippet"]
    assert titles(search(q="python -senior")) == {"Data Engineer"}
    assert titles(search(q='"data engineer"')) == {"Data Engineer"}
    assert titles(search(q="kube")) == {"Senior Python Backend Engineer"}  # prefix match
    assert titles(search(q="spark OR sell")) == {"Data Engineer", "Enterprise Sales Manager"}
    assert search(q="))((")["total"] == 0


def test_filters_never_match_unknown_values(data):
    assert titles(search(country="India")) == {"Senior Python Backend Engineer", "Data Engineer"}
    assert titles(search(country="unknown")) == {"Enterprise Sales Manager"}
    assert titles(search(city="bengaluru")) == {"Senior Python Backend Engineer"}
    assert titles(search(city="APAC")) == {"Enterprise Sales Manager"}  # raw location text
    assert titles(search(workplace="remote")) == {"Enterprise Sales Manager"}
    assert titles(search(posted_within_days=7)) == {"Senior Python Backend Engineer"}
    assert titles(search(has_salary=True)) == {"Enterprise Sales Manager"}
    assert "Enterprise Sales Manager" not in titles(search(exclude="sales"))


def test_experience_keeps_unstated_requirements(data):
    # 2 years: ML (1-3) fits, Python (5-8) doesn't, jobs with no stated range are kept
    assert titles(search(experience=2)) == {
        "ML Engineer",
        "Data Engineer",
        "Enterprise Sales Manager",
    }


def test_new_since_and_run_filters(data):
    since = (utcnow() - timedelta(days=1)).isoformat()
    assert titles(search(seen_after=since)) == {"Enterprise Sales Manager", "ML Engineer"}
    assert titles(search(run_id=data["run_id"])) == {"Enterprise Sales Manager"}


def test_sort_puts_unknown_last_both_ways(data):
    desc = [j["posted_date"] for j in search(sort="posted")["items"]]
    asc = [j["posted_date"] for j in search(sort="posted", order="asc")["items"]]
    assert desc[0] > desc[1] and desc[2:] == [None, None]
    assert asc[0] < asc[1] and asc[2:] == [None, None]


def test_profile_applies_config_filters(data, monkeypatch):
    cfg = {"filters": {"target_keywords": ["engineer"], "exclude_keywords": ["senior"],
                       "locations": ["Pune", "Remote"], "remote_ok": True}}  # fmt: skip
    monkeypatch.setattr("jobhunt.api.query.load_user_config", lambda: cfg)
    assert titles(search(profile=True)) == {"Data Engineer"}


def test_facets(data):
    body = client.get("/jobs/facets").json()
    assert {"value": CO, "count": 4} in body["company"]
    assert any(x["value"] is None for x in body["country"])


# ---------------------------------------------------------------- detail, files, tracking


def test_job_detail_lists_files(data):
    r = client.get(f"/jobs/{data['ids']['py']}")
    assert r.status_code == 200
    d = r.json()
    assert d["description_html"] == "<p>Build APIs</p>"
    assert {f["name"] for f in d["files"]} == {"description.html", "job.json"}
    assert client.get("/jobs/987654321").status_code == 404


def test_files_are_served_inert_and_confined(data):
    pk = data["ids"]["py"]
    r = client.get(f"/jobs/{pk}/files/description.html")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert r.headers["content-security-policy"] == "sandbox"
    assert client.get(f"/jobs/{pk}/files/job.json").headers["content-type"] == "application/json"
    assert client.get(f"/jobs/{pk}/files/..%2F..%2F..%2Ftest.db").status_code == 404
    assert client.get(f"/jobs/{pk}/files/nope.txt").status_code == 404


def test_patch_tracking_fields(data):
    pk = data["ids"]["de"]
    r = client.patch(f"/jobs/{pk}", json={"track_status": "applied", "applied_on": "2026-11-20",
                                          "notes": "referral from A"})  # fmt: skip
    assert r.status_code == 200
    assert (r.json()["track_status"], r.json()["applied_on"]) == ("applied", "2026-11-20")
    # only sent fields change; explicit null clears
    r = client.patch(f"/jobs/{pk}", json={"applied_on": None})
    assert r.json()["applied_on"] is None and r.json()["notes"] == "referral from A"
    assert r.json()["track_status"] == "applied"
    assert titles(search(status="applied")) == {"Data Engineer"}
    assert client.patch(f"/jobs/{pk}", json={"track_status": "ghosted"}).status_code == 422
    assert client.patch(f"/jobs/{pk}", json={"track_status": None}).status_code == 422
    assert client.patch(f"/jobs/{pk}", json={"role_title": "x"}).status_code == 422
    assert client.patch("/jobs/987654321", json={"notes": "x"}).status_code == 404


# ---------------------------------------------------------------- export


def test_export_matches_search(data):
    r = client.get("/export", params={"company": CO, "q": "python", "include_description": True})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert {x["role_title"] for x in rows} == {"Senior Python Backend Engineer", "Data Engineer"}
    py = next(x for x in rows if x["job_id"] == "1")
    assert py["salary_raw"] == "" and py["description_text"].startswith("Build APIs")


# ---------------------------------------------------------------- companies, runs


def test_companies(data):
    body = client.get("/companies", params={"q": "ApiCo"}).json()
    assert [(c["name"], c["active_jobs"]) for c in body] == [(CO, 4)]
    assert client.get("/companies", params={"status": "NOPE"}).json() == []
    d = client.get(f"/companies/{data['company_id']}").json()
    assert d["active_jobs"] == 4 and d["recent_errors"] == []
    assert client.get("/companies/987654321").status_code == 404


def test_runs(data):
    runs = client.get("/runs", params={"limit": 500}).json()
    assert any(r["id"] == data["run_id"] for r in runs)
    assert client.get(f"/runs/{data['run_id']}").json()["errors"] == []
    assert client.get("/runs/987654321").status_code == 404


# ---------------------------------------------------------------- scrape trigger


class FakeProc:
    pid = 4242

    def __init__(self, *a, **kw):
        FakeProc.args = a[0]
        self.done = False

    def poll(self):
        return 0 if self.done else None


def test_scrape_start_validates_and_refuses_overlap(data, monkeypatch):
    monkeypatch.setattr(launcher.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(launcher, "_proc", None)
    assert client.post("/scrape", json={"companies": ["No Such Co"]}).status_code == 422
    assert client.post("/scrape", json={"adapters": ["nope"]}).status_code == 422
    r = client.post("/scrape", json={"companies": [CO], "adapters": ["greenhouse"]})
    assert r.status_code == 202 and r.json()["running"] and r.json()["pid"] == 4242
    assert FakeProc.args[-5:] == ["--exact", "--company", CO, "--adapter", "greenhouse"]
    assert client.post("/scrape").status_code == 409  # our child still running
    launcher._proc.done = True
    assert client.get("/scrape").json()["running"] is False


def test_scrape_refuses_while_another_run_is_running(data, monkeypatch):
    monkeypatch.setattr(launcher.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(launcher, "_proc", None)
    with SessionLocal() as s:
        stale = ScrapeRun(kind="scrape", trigger="cli", status="running",
                          started_at=utcnow() - timedelta(days=2))  # fmt: skip
        live = ScrapeRun(kind="scrape", trigger="cli", status="running", started_at=utcnow())
        s.add_all([stale, live])
        s.commit()
        live_id = live.id
    r = client.post("/scrape")
    assert r.status_code == 409 and f"run {live_id}" in r.json()["detail"]
    with SessionLocal() as s:
        s.get(ScrapeRun, live_id).status = "done"
        s.commit()
    assert client.post("/scrape").status_code == 202  # the 2-day-old 'running' row is stale


# ---------------------------------------------------------------- schedule, saved searches


def test_scheduler_uses_config_time(monkeypatch):
    cfg = {"schedule": {"daily_scrape_time": "07:30", "timezone": "Asia/Kolkata"}}
    monkeypatch.setattr(scheduler, "load_user_config", lambda: cfg)
    scheduler.start()
    try:
        nxt = scheduler.next_run()
        assert (nxt.hour, nxt.minute, str(nxt.tzinfo)) == (7, 30, "Asia/Kolkata")
        # a run missed while the machine slept is caught up, and the clock is re-checked often
        assert scheduler._scheduler.get_job(scheduler.JOB_ID).misfire_grace_time is None
        assert scheduler._scheduler.get_job("clock_tick").trigger.interval.total_seconds() == 60
        assert client.get("/schedule").json()["daily_time"] == "07:30"
    finally:
        scheduler.stop()
    assert scheduler.next_run() is None


def test_saved_searches_crud():
    r = client.post("/saved-searches", json={"name": "py blr", "filters": {"q": "python"}})
    assert r.status_code == 201
    sid = r.json()["id"]
    assert client.post("/saved-searches", json={"name": "py blr", "filters": {}}).status_code == 409
    r = client.patch(f"/saved-searches/{sid}", json={"filters": {"q": "python", "city": ["Pune"]}})
    assert r.json()["filters"]["city"] == ["Pune"] and r.json()["name"] == "py blr"
    assert any(x["id"] == sid for x in client.get("/saved-searches").json())
    assert client.delete(f"/saved-searches/{sid}").status_code == 204
    assert client.delete(f"/saved-searches/{sid}").status_code == 404
