"""Jobs without a description: paused companies, matching, and asking Workday again."""

import asyncio
import json
from argparse import Namespace
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text

from jobhunt import planner, scrape
from jobhunt.adapters import runner
from jobhunt.adapters import workday as wd
from jobhunt.adapters.base import CompanyRef
from jobhunt.api.scrape_health import _missing_text_query
from jobhunt.crawl.polite import CachedResponse
from jobhunt.db import SessionLocal, engine
from jobhunt.main import app
from jobhunt.matching import run as match_run
from jobhunt.matching.config import config_from_body, load_config
from jobhunt.models import (
    Company,
    Job,
    MatchConfig,
    MatchFirstSeen,
    MatchResult,
    MatchRun,
    ResumeProfile,
)
from jobhunt.util import utcnow


@pytest.fixture
def companies():
    now = utcnow()
    names = ["MD Open", "MD Paused"]
    with SessionLocal() as s:
        rows = [
            Company(name=n, slug=n.lower().replace(" ", "-"), detected_platform="Greenhouse",
                    board_token=n[3:].lower())
            for n in names
        ]  # fmt: skip
        s.add_all(rows)
        s.flush()

        def job(c, jid, text):
            s.add(Job(company_id=c.id, company_name=c.name, job_id=jid, is_active=True,
                      role_title="Data Engineer", description_text=text, first_seen_at=now,
                      last_seen_at=now, posted_date=date(2026, 12, 20),
                      experience_min_years=2, experience_max_years=6))  # fmt: skip

        job(rows[0], "with-text", "Requirements\nPython, SQL and Excel")
        job(rows[0], "no-text", None)
        job(rows[0], "empty-text", "")
        job(rows[1], "paused", None)
        s.commit()
    yield names
    with SessionLocal() as s:
        for model, col in ((Job, Job.company_name), (Company, Company.name)):
            for row in s.scalars(select(model).where(col.in_(names))):
                s.delete(row)
        s.commit()


@pytest.fixture
def one_paused(monkeypatch):
    reasons = {"MD Paused": "no text"}
    for module in (planner, scrape, match_run):
        monkeypatch.setattr(module, "paused", lambda: reasons)


def test_every_paused_name_has_a_reason():
    entries = yaml.safe_load(runner.PAUSED.read_text())
    assert entries and all(isinstance(v, str) and v for v in entries.values())


def test_paused_company_is_skipped_unless_named(companies, one_paused):
    due, skipped = planner.plan(datetime.now(ZoneInfo("UTC")), ZoneInfo("UTC"))
    assert "MD Open" in {p.name for p in due}
    assert {k.name: k.reason for k in skipped}["MD Paused"] == "paused: no text"

    def picked(**kw):
        args = Namespace(**{"company": None, "exact": False, "adapter": None, "batch": None, **kw})
        return {c.name for c in scrape.select_companies(args)}

    assert "MD Open" in picked() and "MD Paused" not in picked()
    assert picked(company=["MD Paused"], exact=True) == {"MD Paused"}


def test_scrape_health_counts_jobs_without_text(companies):
    rows = TestClient(app).get("/analytics/scrape").json()["missing_text"]
    got = {r["name"]: (r["without_text"], r["open_jobs"]) for r in rows}
    assert got["MD Open"] == (2, 3) and got["MD Paused"] == (1, 1)


def test_missing_text_query_uses_its_indexes_and_matches_a_full_count(companies):
    query = _missing_text_query()
    sql = str(query.compile(engine, compile_kwargs={"literal_binds": True}))
    with SessionLocal() as s:
        plan = " ".join(r[3] for r in s.execute(text("EXPLAIN QUERY PLAN " + sql)))
        no_text = func.count(Job.id).filter(func.coalesce(Job.description_text, "") == "")
        full = select(Job.company_id, func.count(Job.id), no_text).where(Job.is_active.is_(True))
        full = full.group_by(Job.company_id).having(no_text > 0)
        assert sorted(map(tuple, s.execute(query))) == sorted(map(tuple, s.execute(full)))
    assert "ix_jobs_missing_text" in plan and "COVERING INDEX ix_jobs_active_company" in plan


class FakeEmbedder:
    """Every text gets the same vector, so all similarities are 1."""

    model_name, dim = "fake", 2

    def embed(self, texts):
        return np.tile(np.array([[1.0, 0.0]], dtype=np.float32), (len(texts), 1))

    def get_or_embed(self, kind, items, *_):
        return self.embed(list(items))


def test_job_without_text_is_scored_as_unknown(companies, one_paused, monkeypatch):
    fake = FakeEmbedder()
    monkeypatch.setattr(match_run.vectors, "make_embedder", lambda cfg: fake)
    monkeypatch.setattr(match_run.vectors, "make_store", lambda cfg, e: fake)
    loaded = load_config()
    facts = {
        "experience": [{"title": "Data Engineer", "bullets": ["Python and SQL"]}],
        "skills": [{"name": n, "evidence": "used_in_experience"} for n in ("Python", "SQL")],
    }
    now = utcnow()
    with SessionLocal() as s:
        resume = ResumeProfile(filename="r.pdf", file_sha256="x", file_path="x", media_type="x",
                               status="ok", parsed={"facts": facts, "inferred": {}},
                               computed={}, created_at=now)  # fmt: skip
        s.add(resume)
        if s.get(MatchConfig, loaded.sha256) is None:
            s.add(MatchConfig(hash=loaded.sha256, body=loaded.body, raw_text="", created_at=now))
        s.flush()
        run = MatchRun(resume_id=resume.id, match_day=date(2026, 12, 25), reason="manual",
                       status="queued", config_hash=loaded.sha256, embedding_model="fake",
                       created_at=now)  # fmt: skip
        s.add(run)
        s.commit()
        run_id, resume_id = run.id, resume.id
    try:
        assert match_run.execute(run_id) == "ok"
        items = TestClient(app).get(f"/matches/{run_id}/results?page_size=200").json()["items"]
        got = {}
        with SessionLocal() as s:
            for r in items:
                got[s.get(Job, r["job_id"]).job_id] = r
        assert "paused" not in got
        assert got["no-text"]["no_description"] and not got["with-text"]["no_description"]
        assert got["no-text"]["req_score"] == 0.35
        assert got["no-text"]["tier"] == "B" and got["with-text"]["tier"] == "A"
        assert got["with-text"]["score"] > got["no-text"]["score"]
    finally:
        with SessionLocal() as s:
            s.execute(delete(MatchFirstSeen).where(MatchFirstSeen.resume_id == resume_id))
            s.execute(delete(MatchResult).where(MatchResult.run_id == run_id))
            s.delete(s.get(MatchRun, run_id))
            s.flush()
            s.delete(s.get(ResumeProfile, resume_id))
            s.commit()


def test_config_saved_before_the_new_key_still_loads():
    body = json.loads(json.dumps(load_config().body))
    del body["requirements"]["no_description_score"]
    assert config_from_body(body).requirements.no_description_score == 0


def test_workday_asks_for_a_few_older_jobs_each_run(monkeypatch):
    # another test may have left Workday in a cooldown, which stops all detail requests
    monkeypatch.setattr(wd.cooldowns, "active", dict)
    monkeypatch.setattr(wd, "load_user_config", lambda: {
        "scrape": {"workday_detail_days": 7, "workday_catch_up_per_run": 2}})  # fmt: skip
    postings = [
        {"title": "T", "externalPath": f"/job/X/T_R{i}", "postedOn": "Posted 20 Days Ago"}
        for i in range(5)
    ]
    asked = []

    class Client:
        def discard_cached_post(self, *_):
            pass

        async def post(self, url, **_):
            body = json.dumps({"total": 5, "jobPostings": postings})
            return CachedResponse(url, 200, {"content-type": "application/json"}, body)

        async def get(self, url, **_):
            asked.append(url.rsplit("_", 1)[-1])
            body = json.dumps({"jobPostingInfo": {"jobDescription": "<p>Text</p>"}})
            return CachedResponse(url, 200, {"content-type": "application/json"}, body)

    company = CompanyRef(name="Acme", slug="acme", platform="Workday",
                         board_token="acme.wd1.myworkdayjobs.com|acme|Site",
                         known_ids=frozenset({"R0"}))  # fmt: skip
    adapter = wd.WorkdayAdapter()
    raws = asyncio.run(adapter.fetch_jobs(company, Client()))
    assert asked == ["R1", "R2"] and len(raws) == 5, adapter.last_note
    assert "2 older jobs asked for their missing text" in adapter.last_note
