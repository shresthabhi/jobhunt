"""Manual import of Darwinbox captures (HAR / saved JSON) saved in the user's own browser."""

import base64
import copy
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from jobhunt import manual_import as mi
from jobhunt.db import SessionLocal
from jobhunt.models import Company, ScrapeRun
from jobhunt.models import Job as JobRow
from jobhunt.util import utcnow

HOST = "importco.darwinbox.in"
# a real list item captured from a Darwinbox portal during discovery (affle, 2026-11)
ITEM = json.loads((Path(__file__).parent / "fixtures/darwinbox_import/list_item.json").read_text())


def item(jid, title):
    it = copy.deepcopy(ITEM)
    it.update(id=jid, title=title, designation_display_name=title)
    return it


def entry(url, body, post=None, b64=False, status=200):
    text = json.dumps(body)
    content = {"mimeType": "application/json", "text": text}
    if b64:
        content = {"mimeType": "application/json", "encoding": "base64",
                   "text": base64.b64encode(text.encode()).decode()}  # fmt: skip
    req = {"method": "POST" if post else "GET", "url": url,
           "headers": [{"name": "Cookie", "value": "secret=1"}]}  # fmt: skip
    if post:
        req["postData"] = {"mimeType": "application/json", "text": json.dumps(post)}
    return {"startedDateTime": "2026-11-29T10:15:00.000+05:30", "request": req,
            "response": {"status": status, "content": content}}  # fmt: skip


def har(tmp_path, entries, name="cap.har"):
    p = tmp_path / name
    p.write_text(json.dumps({"log": {"version": "1.2", "entries": entries}}))
    return p


LIST = f"https://{HOST}/ms/candidateapi/job/alljobs?companyId=main"


@pytest.fixture
def company(monkeypatch):
    name = f"ImportCo {utcnow().timestamp()}"
    with SessionLocal() as s:
        c = Company(name=name, slug=name.lower().replace(" ", "-").replace(".", "-"),
                    detected_platform="Darwinbox", board_token=HOST, status="BLOCKED",
                    error="Cloudflare 403")  # fmt: skip
        s.add(c)
        s.commit()
    monkeypatch.setattr("jobhunt.adapters.runner.overrides", lambda: {})
    return name


def jobs_of(name):
    with SessionLocal() as s:
        return {r.job_id: r for r in s.scalars(select(JobRow).where(JobRow.company_name == name))}


def test_har_import_complete_list(tmp_path, company):
    detail = {"message": {"job": {**item("j1", "Data Engineer"), "jd": "<p>Build pipelines</p>",
                                  "timezone": "Asia/Kolkata"}}}  # fmt: skip
    p = har(tmp_path, [
        entry(LIST, {"data": [item("j1", "Data Engineer"), item("j2", "Sales Lead")]},
              post={"companyId": "main", "page": 1, "sort_option": "new", "limit": 10}),
        entry(f"https://{HOST}/ms/candidateapi/job/j1?companyId=main", detail, b64=True),
        entry("https://other.darwinbox.in/ms/candidateapi/job/alljobs?companyId=main",
              {"data": [item("x9", "Not ours")]}, post={"page": 1, "limit": 10}),
        entry("https://www.google-analytics.com/collect", {"ok": 1}),
    ])  # fmt: skip
    out = mi.run(company, [p])
    assert out["complete"] and out["new"] == 2
    rows = jobs_of(company)
    assert set(rows) == {"j1", "j2"}  # other host ignored
    j1, j2 = rows["j1"], rows["j2"]
    assert j1.source_platform == "Darwinbox (manual import)"
    assert "captured 2026-11-29" in out["note"]
    assert j1.description_text == "Build pipelines"
    assert j1.posted_date is not None  # detail timezone present -> epoch converted
    assert j2.description_text is None and j2.posted_date is None  # no detail -> raw only
    assert j2.posted_date_raw == str(ITEM["posted_on"])
    assert j1.city == "Mumbai" and j1.experience_min_years == 3
    assert j1.source_url == f"https://{HOST}/ms/candidatev2/main/careers/jobDetails/j1"
    with SessionLocal() as s:
        c = s.scalar(select(Company).where(Company.name == company))
        assert c.status == "BLOCKED"  # the live verdict is kept
        assert "manual import" in c.last_note and "complete list" in c.last_note
        assert s.scalar(select(ScrapeRun).where(ScrapeRun.id == out["run_id"])).kind == "import"

    # a later complete capture without j2 closes it
    p2 = har(tmp_path, [entry(LIST, {"data": [item("j1", "Data Engineer")]},
                              post={"page": 1, "limit": 10})], "cap2.har")  # fmt: skip
    assert mi.run(company, [p2])["closed"] == 1
    assert not jobs_of(company)["j2"].is_active


def test_partial_capture_closes_nothing(tmp_path, company):
    full = [item(f"p{i}", f"Role {i}") for i in range(10)]
    first = har(tmp_path, [entry(LIST, {"data": full}, post={"page": 1, "limit": 10})])
    assert mi.run(company, [first])["complete"] is False  # a full page: more may follow
    # page 2 missing, page 3 short: still not provably complete
    gap = har(tmp_path, [
        entry(LIST, {"data": full[:3]}, post={"page": 1, "limit": 10}),
        entry(LIST, {"data": [item("p99", "Late")]}, post={"page": 3, "limit": 10}),
    ], "gap.har")  # fmt: skip
    out = mi.run(company, [gap])
    assert out["complete"] is False and out["closed"] == 0
    assert "partial capture" in out["note"]
    assert all(r.is_active for r in jobs_of(company).values())


def test_saved_json_response(tmp_path, company):
    p = tmp_path / "alljobs.json"
    p.write_text(json.dumps({"data": [item("s1", "Analyst")]}))
    out = mi.run(company, [p])
    assert out["new"] == 1 and not out["complete"]  # page number unknown
    assert "file modified" in out["note"]


def test_nothing_usable_is_an_error(tmp_path, company):
    p = har(tmp_path, [entry("https://other.darwinbox.in/ms/candidateapi/job/alljobs",
                             {"data": [item("x", "X")]}, post={"page": 1, "limit": 10})])  # fmt: skip
    with pytest.raises(mi.ImportError_, match="other hosts"):
        mi.run(company, [p])
    with SessionLocal() as s:
        run = s.scalars(select(ScrapeRun).order_by(ScrapeRun.id.desc())).first()
        assert run.kind == "import" and run.status == "failed"


def test_rejects_non_darwinbox_company(tmp_path, company):
    with SessionLocal() as s:
        s.add(Company(name="GH Co import", slug="gh-co-import", detected_platform="Greenhouse",
                      board_token="ghco"))  # fmt: skip
        s.commit()
    with pytest.raises(mi.ImportError_, match="not a Darwinbox"):
        mi.run("GH Co import", [har(tmp_path, [])])
