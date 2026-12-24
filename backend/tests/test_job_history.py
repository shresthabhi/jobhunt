"""The per-job history (job_events) and the "Updated" date shown to candidates."""

import hashlib
import json
from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_storage import company, make, persist, rows  # noqa: F401  (company is a fixture)

from jobhunt.db import SessionLocal
from jobhunt.main import app
from jobhunt.models import JobEvent
from jobhunt.storage import content_hash
from jobhunt.util import utcnow

D1, D5, D9 = date(2026, 12, 1), date(2026, 12, 5), date(2026, 12, 9)


def events(ref, jid="1"):
    with SessionLocal() as s:
        q = select(JobEvent).where(JobEvent.job_pk == rows(ref)[jid].id).order_by(JobEvent.id)
        return [(e.kind, e.changes) for e in s.scalars(q)]


def dated(ref, day, **fields):
    """A job from a source whose only date moves when the posting is edited (Accenture)."""
    job, raw = make(ref, "1")
    update = {"posted_date": day, "posted_date_raw": str(day), "source_updated_date": day}
    return job.model_copy(update=update | fields), raw


def test_open_job_keeps_its_first_date_when_the_source_edits_it(company):  # noqa: F811
    cid, ref = company
    persist(cid, ref, [dated(ref, D1)])
    assert rows(ref)["1"].edited_date is None

    res = persist(cid, ref, [dated(ref, D5)])
    row = rows(ref)["1"]
    assert (res.new, res.reactivated, res.updated) == (0, 0, 1)
    assert (row.posted_date, row.posted_date_raw, row.edited_date) == (D1, str(D1), D5)

    res = persist(cid, ref, [dated(ref, D5)])  # nothing moved: no second event, no feed update
    assert (res.updated, rows(ref)["1"].posted_date) == (0, D1)
    persist(cid, ref, [dated(ref, D9)])
    assert events(ref) == [
        ("opened", None),
        ("edited", {"source_updated_date": [str(D1), str(D5)]}),
        ("edited", {"source_updated_date": [str(D5), str(D9)]}),
    ]


def test_one_day_apart_from_another_source_is_not_an_edit(company):  # noqa: F811
    cid, ref = company
    persist(cid, ref, [dated(ref, D1, source_platform="Workday", source_updated_date=None)])
    for _ in range(2):
        persist(cid, ref, [dated(ref, D1 + timedelta(days=1))])
    assert rows(ref)["1"].posted_date == D1
    assert rows(ref)["1"].edited_date is None


def test_reopened_job_takes_the_new_date_and_drops_the_badge(company):  # noqa: F811
    cid, ref = company
    other = make(ref, "2")
    persist(cid, ref, [dated(ref, D1), other])
    persist(cid, ref, [dated(ref, D5), other])
    persist(cid, ref, [other])
    persist(cid, ref, [dated(ref, D9), other])

    row = rows(ref)["1"]
    assert (row.posted_date, row.edited_date, row.is_active) == (D9, None, True)
    assert [k for k, _ in events(ref)] == ["opened", "edited", "closed", "reopened"]
    assert events(ref)[-1][1] == {"posted_date": [str(D1), str(D9)]}


def test_edited_text_is_logged_but_formatting_and_moves_are_not(company):  # noqa: F811
    cid, ref = company

    def item(**fields):
        job, raw = make(ref, "1")
        return job.model_copy(update={"location_raw": "Pune; Delhi", **fields}), raw

    persist(cid, ref, [item()])
    persist(cid, ref, [item(location_raw="Delhi;  Pune", description_text="Build  things\n")])
    persist(cid, ref, [item(source_platform="Lever", role_title="Engineer II")])
    persist(cid, ref, [item(source_platform="Lever", role_title="Engineer II", salary_raw="10")])
    assert events(ref) == [("opened", None)]  # reworded by another source, or a field added
    assert rows(ref)["1"].edited_date is None

    persist(cid, ref, [item(source_platform="Lever", role_title="Lead", description_text="New")])
    assert events(ref)[1:] == [
        (
            "edited",
            {
                "role_title": ["Engineer II", "Lead"],
                "description_text": ["12 characters", "3 characters"],
            },
        )
    ]
    assert rows(ref)["1"].edited_date == utcnow().date()


def test_history_endpoint(company):  # noqa: F811
    cid, ref = company
    persist(cid, ref, [dated(ref, D1)])
    persist(cid, ref, [dated(ref, D5)])
    pk = rows(ref)["1"].id
    client = TestClient(app)

    assert [e["kind"] for e in client.get(f"/jobs/{pk}/history").json()] == ["opened", "edited"]
    assert client.get(f"/jobs/{pk}").json()["edited_date"] == str(D5)
    assert client.get("/jobs/999999999/history").status_code == 404


def test_new_field_does_not_change_stored_hashes(company):  # noqa: F811
    """Otherwise every stored job would count as updated once and be re-sent in the feed."""
    _, ref = company
    job, _ = make(ref, "1")
    before = job.model_dump(mode="json", exclude={"attachments", "source_updated_date"})
    stored = hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()

    assert content_hash(job) == stored
    assert content_hash(job.model_copy(update={"source_updated_date": D1})) != stored
