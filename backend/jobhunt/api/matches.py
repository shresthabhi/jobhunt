"""/matches: start a match run for a resume, follow it, and read its results.

Only `matching.config` and `matching.launcher` are imported here, never `matching.vectors`,
so the API process does not load the embedding model. The scoring runs in a child process
(see jobhunt/matching/launcher.py).
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from collections.abc import Iterator
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import Select, and_, func, select
from sqlalchemy.orm import Session

from jobhunt.db import get_session
from jobhunt.matching import launcher
from jobhunt.matching.config import ConfigError, load_config
from jobhunt.models import (
    Job,
    MatchConfig,
    MatchFirstSeen,
    MatchResult,
    MatchRun,
    ResumeProfile,
)

router = APIRouter(tags=["matches"])

RESULT_COLUMNS = [c.key for c in MatchResult.__table__.columns]
JOB_COLUMNS = ["company_name", "role_title", "location_raw", "workplace_type", "sort_date",
               "apply_url"]  # fmt: skip


def _resume(session: Session, resume_id: int) -> ResumeProfile:
    resume = session.get(ResumeProfile, resume_id)
    if resume is None:
        raise HTTPException(404, "No such resume")
    return resume


def _run(session: Session, run_id: int) -> MatchRun:
    run = session.get(MatchRun, run_id)
    if run is None:
        raise HTTPException(404, "No such run")
    return run


def _summary(run: MatchRun) -> dict[str, Any]:
    duration = (
        (run.finished_at - run.started_at).total_seconds()
        if run.finished_at and run.started_at
        else None
    )
    return {
        "id": run.id,
        "resume_id": run.resume_id,
        "match_day": run.match_day,
        "reason": run.reason,
        "status": run.status,
        "stage": run.stage,
        "error": run.error,
        "active_jobs": run.active_jobs,
        "shortlisted": run.shortlisted,
        "tier_a": run.tier_a,
        "tier_b": run.tier_b,
        "tier_c": run.tier_c,
        "new_in_run": run.new_in_run,
        "new_in_day": run.new_in_day,
        "config_hash": run.config_hash,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
        "duration_s": duration,
    }


def _current_hash() -> str | None:
    try:
        return load_config().sha256
    except ConfigError:
        return None


def _run_detail(session: Session, run: MatchRun) -> dict[str, Any]:
    launcher.check(session, run)
    resume = session.get(ResumeProfile, run.resume_id)
    cfg = session.get(MatchConfig, run.config_hash)
    return _summary(run) | {
        "embedding_model": run.embedding_model,
        "resume_schema_version": run.resume_schema_version,
        "resume_extracted_at": run.resume_extracted_at,
        "started_at": run.started_at,
        "resume_name": resume.filename if resume else None,
        "config": {
            "hash": cfg.hash,
            "body": cfg.body,
            "raw_text": cfg.raw_text,
            "is_current": cfg.hash == _current_hash(),
        },
    }


def _page(session: Session, stmt: Select, page: int, page_size: int) -> tuple[int, list[dict]]:
    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = session.execute(stmt.offset((page - 1) * page_size).limit(page_size)).mappings()
    return total or 0, [dict(r) for r in rows]


# The run had no text to score, and the job still has none.
NO_DESCRIPTION = and_(
    MatchResult.req_keyword.is_(None),
    MatchResult.req_embedding.is_(None),
    func.coalesce(Job.description_text, "") == "",
).label("no_description")


def _result_select(*extra: Any) -> Select:
    return select(
        *(getattr(MatchResult, c) for c in RESULT_COLUMNS),
        *(getattr(Job, c) for c in JOB_COLUMNS),
        NO_DESCRIPTION,
        *extra,
    ).join(Job, Job.id == MatchResult.job_id)


# --- CSV export ---------------------------------------------------------------------------
# Job columns the CSV needs beyond JOB_COLUMNS.
CSV_JOB_EXTRA = (
    Job.source_url, Job.city, Job.country, Job.department, Job.employment_type,
    Job.posted_date, Job.experience_raw, Job.salary_raw,
)  # fmt: skip

# (CSV header, how to get the value from a result row). Unknown values are written empty.
CSV_FIELDS: list[tuple[str, Any]] = [
    ("tier", "tier"),
    ("score", "score"),
    ("title_score", "title_score"),
    ("requirements_score", "req_score"),
    ("description_missing", lambda r: "yes" if r["no_description"] else "no"),
    ("experience_score", "exp_score"),
    ("recency_score", "recency_score"),
    ("job_title", "role_title"),
    ("company", "company_name"),
    ("location", "location_raw"),
    ("city", "city"),
    ("country", "country"),
    ("remote", lambda r: "yes" if r["workplace_type"] == "remote" else "no"),
    ("workplace_type", "workplace_type"),
    ("employment_type", "employment_type"),
    ("department", "department"),
    ("apply_link", lambda r: r["apply_url"] or r["source_url"]),
    ("posting_url", "source_url"),
    ("posted_date", "posted_date"),
    ("age_days", "age_days"),
    ("matched_resume_title", "matched_resume_title"),
    ("skills_matched", lambda r: "; ".join(r["skills_matched"] or [])),
    ("skills_missing", lambda r: "; ".join(r["skills_missing"] or [])),
    ("requirements_keyword", "req_keyword"),
    ("requirements_embedding", "req_embedding"),
    ("job_experience_text", "experience_raw"),
    ("experience_band_min", "exp_min"),
    ("experience_band_max", "exp_max"),
    ("experience_band_source", "exp_source"),
    ("salary", "salary_raw"),
    ("new_in_run", lambda r: "yes" if r["new_in_run"] else "no"),
    ("new_in_day", lambda r: "yes" if r["new_in_day"] else "no"),
    ("job_id", "job_id"),
]


def _csv_value(row: Any, get: Any) -> Any:
    v = get(row) if callable(get) else row[get]
    return "" if v is None else v


def _csv_response(
    session: Session, stmt: Select, name: str, first_matched: bool = False
) -> StreamingResponse:
    """Stream every row of `stmt` (no paging) as CSV, columns as in CSV_FIELDS, plus
    `first_matched_at` for the "new on day" list."""
    fields = CSV_FIELDS + ([("first_matched_at", "first_matched_at")] if first_matched else [])

    def rows() -> Iterator[str]:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([h for h, _ in fields])
        for row in session.execute(stmt.execution_options(yield_per=500)).mappings():
            w.writerow([_csv_value(row, get) for _, get in fields])
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate()
        yield buf.getvalue()

    return StreamingResponse(
        rows(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


# --- endpoints ----------------------------------------------------------------------------
@router.get("/scoring-config")
def scoring_config() -> dict:
    """Is scoring.yaml valid right now? Lets the page show a problem before the click."""
    try:
        return {"ok": True, "hash": load_config().sha256}
    except ConfigError as e:
        return {"ok": False, "error": str(e)}


@router.post("/resumes/{resume_id}/matches", status_code=202)
def start_match(resume_id: int, session: Session = Depends(get_session)) -> dict:
    """Start a match run for the resume. Poll GET /matches/{run_id} for progress."""
    resume = _resume(session, resume_id)
    if resume.status != "ok":
        raise HTTPException(409, "Extract the resume first")
    try:
        run = launcher.start(session, resume_id)
    except ConfigError as e:
        raise HTTPException(400, str(e)) from e
    except launcher.AlreadyRunning as e:
        raise HTTPException(409, str(e)) from e
    return _run_detail(session, run)


@router.get("/resumes/{resume_id}/matches")
def list_matches(resume_id: int, session: Session = Depends(get_session)) -> dict:
    """The resume's runs grouped by match day, newest first."""
    _resume(session, resume_id)
    active = launcher.active_run(session)
    runs = session.scalars(
        select(MatchRun)
        .where(MatchRun.resume_id == resume_id)
        .order_by(MatchRun.match_day.desc(), MatchRun.id.desc())
    ).all()
    for r in runs:
        launcher.check(session, r)
    new_by_day = dict(
        session.execute(
            select(MatchFirstSeen.first_matched_on, func.count())
            .where(MatchFirstSeen.resume_id == resume_id)
            .group_by(MatchFirstSeen.first_matched_on)
        ).all()
    )
    by_day: dict[date, list[MatchRun]] = defaultdict(list)
    for r in runs:
        by_day[r.match_day].append(r)
    days = [
        {
            "match_day": day,
            "result_run_id": next((r.id for r in day_runs if r.status == "ok"), None),
            "new_today": new_by_day.get(day, 0),
            "runs": [_summary(r) for r in day_runs],
        }
        for day, day_runs in by_day.items()
    ]
    return {"active_run_id": active.id if active else None, "days": days}


@router.get("/matches/{run_id}")
def get_match(run_id: int, session: Session = Depends(get_session)) -> dict:
    return _run_detail(session, _run(session, run_id))


def _results_stmt(
    session: Session,
    run_id: int,
    tier: list[str] | None,
    new: str | None,
    remote: bool,
    *extra: Any,
) -> Select:
    """The run's results with the page's filters, in page order."""
    _run(session, run_id)
    if new is not None and new != "run":
        raise HTTPException(400, "new must be 'run'")
    stmt = _result_select(*extra).where(
        MatchResult.run_id == run_id, MatchResult.tier.in_(tier or ["A", "B"])
    )
    if new == "run":
        stmt = stmt.where(MatchResult.new_in_run.is_(True))
    if remote:
        stmt = stmt.where(Job.workplace_type == "remote")
    return stmt.order_by(
        MatchResult.tier,
        MatchResult.score.desc(),
        MatchResult.recency_score.desc(),
        MatchResult.job_id,
    )


@router.get("/matches/{run_id}/results")
def match_results(
    run_id: int,
    tier: list[str] | None = Query(None),
    new: str | None = None,
    remote: bool = False,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=200),
    session: Session = Depends(get_session),
) -> dict:
    """The run's shortlisted jobs; tiers A and B unless `tier` says otherwise."""
    stmt = _results_stmt(session, run_id, tier, new, remote)
    total, items = _page(session, stmt, page, page_size)
    return {"total": total, "page": page, "page_size": page_size, "items": items}


@router.get("/matches/{run_id}/results.csv")
def match_results_csv(
    run_id: int,
    tier: list[str] | None = Query(None),
    new: str | None = None,
    remote: bool = False,
    session: Session = Depends(get_session),
) -> StreamingResponse:
    """Every result matching the same filters as GET /matches/{run_id}/results, as CSV."""
    stmt = _results_stmt(session, run_id, tier, new, remote, *CSV_JOB_EXTRA)
    tiers = "".join(sorted(set(tier or ["A", "B"])))
    name = f"match-run-{run_id}-tier-{tiers}{'-new' if new else ''}{'-remote' if remote else ''}"
    return _csv_response(session, stmt, name)


def _new_stmt(session: Session, resume_id: int, day: date, remote: bool, *extra: Any) -> Select:
    """Jobs first matched for the resume on `day`, joined to the run that first matched them."""
    _resume(session, resume_id)
    stmt = (
        _result_select(MatchFirstSeen.first_matched_at, *extra)
        .join(
            MatchFirstSeen,
            (MatchFirstSeen.run_id == MatchResult.run_id)
            & (MatchFirstSeen.job_id == MatchResult.job_id),
        )
        .where(MatchFirstSeen.resume_id == resume_id, MatchFirstSeen.first_matched_on == day)
    )
    if remote:
        stmt = stmt.where(Job.workplace_type == "remote")
    return stmt.order_by(MatchResult.tier, MatchResult.score.desc(), MatchResult.job_id)


@router.get("/resumes/{resume_id}/new")
def new_on_day(
    resume_id: int,
    day: date,
    remote: bool = False,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=200),
    session: Session = Depends(get_session),
) -> dict:
    """Jobs first matched (tier A or B) for this resume on `day`, with the scores of the run
    that first matched them."""
    stmt = _new_stmt(session, resume_id, day, remote)
    total, items = _page(session, stmt, page, page_size)
    return {"day": day, "total": total, "page": page, "page_size": page_size, "items": items}


@router.get("/resumes/{resume_id}/new.csv")
def new_on_day_csv(
    resume_id: int,
    day: date,
    remote: bool = False,
    session: Session = Depends(get_session),
) -> StreamingResponse:
    """Every job of GET /resumes/{resume_id}/new for the same day and filter, as CSV."""
    stmt = _new_stmt(session, resume_id, day, remote, *CSV_JOB_EXTRA)
    name = f"resume-{resume_id}-new-{day:%Y%m%d}{'-remote' if remote else ''}"
    return _csv_response(session, stmt, name, first_matched=True)
