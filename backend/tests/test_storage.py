"""Storage rules: dedupe, folders, new/updated/closed tracking, feed timestamps."""

import json
from datetime import date

import pytest
from sqlalchemy import select

from jobhunt.adapters.base import CompanyRef, Job, RawJob
from jobhunt.db import SessionLocal
from jobhunt.models import Company, NewJobEvent, ScrapeRun
from jobhunt.models import Job as JobRow
from jobhunt.settings import get_settings
from jobhunt.storage import job_dir_name, persist_company
from jobhunt.util import utcnow


@pytest.fixture
def company():
    with SessionLocal() as s:
        name = f"StoreCo {utcnow().timestamp()}"
        c = Company(name=name, slug=name.lower().replace(" ", "-").replace(".", "-"))
        s.add(c)
        s.commit()
        return c.id, CompanyRef(name=c.name, slug=c.slug, platform="Greenhouse", board_token="x")


def new_run() -> int:
    with SessionLocal() as s:
        r = ScrapeRun(kind="scrape", trigger="test", started_at=utcnow())
        s.add(r)
        s.commit()
        return r.id


def make(ref, jid, title="Engineer", desc="<p>Build things</p>"):
    job = Job(job_id=jid, company_name=ref.name, role_title=title, description_html=desc,
              description_text="Build things" if desc else None, source_platform="Greenhouse",
              source_url=f"https://x/{jid}")  # fmt: skip
    return job, RawJob(source_id=jid, source_url=job.source_url, listing={"id": jid})


def persist(cid, ref, items, complete=True):
    jobs, raws = zip(*items, strict=True) if items else ((), ())
    return persist_company(cid, ref, list(jobs), list(raws), new_run(), complete)


def rows(ref):
    with SessionLocal() as s:
        return {
            r.job_id: r for r in s.scalars(select(JobRow).where(JobRow.company_name == ref.name))
        }


def test_first_run_inserts_and_writes_folders(company):
    cid, ref = company
    res = persist(cid, ref, [make(ref, "1"), make(ref, "2", desc=None), make(ref, "1")])
    assert (res.new, res.duplicates) == (2, 1)
    r = rows(ref)
    assert set(r) == {"1", "2"} and all(x.is_active for x in r.values())
    folder = get_settings().data_dir / r["1"].files_dir
    doc = json.loads((folder / "job.json").read_text())
    assert doc["role_title"] == "Engineer" and doc["is_active"] is True
    assert (folder / "description.html").read_text() == "<p>Build things</p>"
    assert json.loads((folder / "raw_response.json").read_text())["listing"] == {"id": "1"}
    # no description in source -> no description files (never an empty placeholder)
    f2 = get_settings().data_dir / r["2"].files_dir
    assert not (f2 / "description.txt").exists() and not (f2 / "description.html").exists()
    with SessionLocal() as s:
        assert s.scalar(select(NewJobEvent).where(NewJobEvent.job_pk == r["1"].id)) is not None


def test_second_run_tracks_new_updated_closed_and_feed_stamps(company):
    cid, ref = company
    persist(cid, ref, [make(ref, "1"), make(ref, "2"), make(ref, "3")])
    before = rows(ref)
    first_seen = before["1"].first_seen_at
    assert all(r.updated_at is not None for r in before.values())
    res = persist(
        cid, ref, [make(ref, "1", title="Senior Engineer"), make(ref, "2"), make(ref, "4")]
    )
    assert (res.new, res.updated, res.unchanged, res.closed) == (1, 1, 1, 1)
    r = rows(ref)
    assert r["3"].is_active is False and r["4"].is_active is True
    assert r["1"].role_title == "Senior Engineer"
    assert r["1"].first_seen_at == first_seen
    # updated_at moves for edited / closed / new jobs, not for jobs merely seen again
    assert r["1"].updated_at > before["1"].updated_at and r["3"].updated_at > before["3"].updated_at
    assert r["2"].updated_at == before["2"].updated_at
    closed_doc = json.loads((get_settings().data_dir / r["3"].files_dir / "job.json").read_text())
    assert closed_doc["is_active"] is False and "closed_detected_at" in closed_doc
    # job reappears -> reactivated, not duplicated
    res = persist(
        cid,
        ref,
        [make(ref, "1", title="Senior Engineer"), make(ref, "2"), make(ref, "3"), make(ref, "4")],
    )
    assert (res.new, res.reactivated) == (0, 1) and rows(ref)["3"].is_active


def test_partial_or_collapsed_runs_never_close(company):
    cid, ref = company
    persist(cid, ref, [make(ref, str(i)) for i in range(20)])
    res = persist(cid, ref, [make(ref, "0")], complete=False)
    assert res.closed == 0 and res.closing_skipped == "adapter result marked partial"
    res = persist(cid, ref, [make(ref, str(i)) for i in range(5)])  # 5 of 20: broken fetch?
    assert res.closed == 0 and "broken fetch" in res.closing_skipped
    assert sum(x.is_active for x in rows(ref).values()) == 20


def test_job_dir_names_are_safe_and_unique():
    assert job_dir_name("4741226005") == "4741226005"
    a, b = job_dir_name("a/b"), job_dir_name("a?b")
    assert "/" not in a and a != b
    assert len(job_dir_name("x" * 300)) <= 90


def test_listing_only_keeps_stored_fields_and_files(company):
    cid, ref = company
    persist(cid, ref, [make(ref, "1")])
    thin, raw = make(ref, "1", title="Engineer (list)", desc=None)
    raw.listing_only = True
    res = persist(cid, ref, [(thin, raw)])
    assert (res.new, res.unchanged, res.closed) == (0, 1, 0)
    r = rows(ref)["1"]
    assert r.role_title == "Engineer" and r.description_text == "Build things" and r.is_active
    folder = get_settings().data_dir / r.files_dir
    assert (folder / "description.html").read_text() == "<p>Build things</p>"
    assert json.loads((folder / "job.json").read_text())["role_title"] == "Engineer"


def test_listing_only_fills_missing_posted_date_without_replacing_details(company):
    cid, ref = company
    persist(cid, ref, [make(ref, "1")])
    original = rows(ref)["1"]
    thin, raw = make(ref, "1", title="Engineer (list)", desc=None)
    raw.listing_only = True
    raw.listing_posted_date = thin.posted_date = date(2026, 12, 1)
    thin.posted_date_raw = "Posted Today"

    res = persist(cid, ref, [(thin, raw)])
    assert (res.updated, res.new) == (1, 0)
    row = rows(ref)["1"]
    assert row.updated_at > original.updated_at and row.posted_date == date(2026, 12, 1)
    assert row.role_title == "Engineer" and row.description_text == "Build things"
    doc = json.loads((get_settings().data_dir / row.files_dir / "job.json").read_text())
    assert doc["posted_date"] == "2026-12-01" and doc["posted_date_raw"] == "Posted Today"
    assert persist(cid, ref, [(thin, raw)]).unchanged == 1


@pytest.mark.parametrize(
    ("listed", "expected"),
    [
        (date(2026, 12, 20), date(2026, 12, 20)),  # reposted: the new date counts
        (date(2026, 9, 1), date(2026, 10, 1)),  # an older date never replaces a newer one
        (None, date(2026, 10, 1)),  # the listing has no date: keep ours
    ],
)
def test_reopened_job_takes_the_new_posting_date(company, listed, expected):
    cid, ref = company

    def item(posted, listing_only=False):
        job, raw = make(ref, "1", desc=None if listing_only else "<p>Build things</p>")
        job.posted_date = posted
        raw.listing_only = listing_only
        return job, raw

    persist(cid, ref, [item(date(2026, 10, 1)), make(ref, "2")])
    persist(cid, ref, [make(ref, "2")])
    assert not rows(ref)["1"].is_active

    res = persist(cid, ref, [item(listed, listing_only=True), make(ref, "2")])
    row = rows(ref)["1"]

    assert (res.reactivated, res.new, row.is_active) == (1, 0, True)
    assert (row.posted_date, row.description_text) == (expected, "Build things")

    # while it stays open, a newer listing date does not move it
    persist(cid, ref, [item(date(2026, 12, 23), listing_only=True), make(ref, "2")])
    assert rows(ref)["1"].posted_date == expected
