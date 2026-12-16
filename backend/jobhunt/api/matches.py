"""/matches: start a match run for a resume, follow it, and read its results.

Only `matching.config` and `matching.launcher` are imported here, never `matching.vectors`,
so the API process does not load the embedding model. The scoring runs in a child process
(see jobhunt/matching/launcher.py).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Select, func, select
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


def _result_select(*extra: Any) -> Select:
    return select(
        *(getattr(MatchResult, c) for c in RESULT_COLUMNS),
        *(getattr(Job, c) for c in JOB_COLUMNS),
        *extra,
    ).join(Job, Job.id == MatchResult.job_id)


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
    _run(session, run_id)
    if new is not None and new != "run":
        raise HTTPException(400, "new must be 'run'")
    stmt = _result_select().where(
        MatchResult.run_id == run_id, MatchResult.tier.in_(tier or ["A", "B"])
    )
    if new == "run":
        stmt = stmt.where(MatchResult.new_in_run.is_(True))
    if remote:
        stmt = stmt.where(Job.workplace_type == "remote")
    stmt = stmt.order_by(
        MatchResult.tier,
        MatchResult.score.desc(),
        MatchResult.recency_score.desc(),
        MatchResult.job_id,
    )
    total, items = _page(session, stmt, page, page_size)
    return {"total": total, "page": page, "page_size": page_size, "items": items}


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
    _resume(session, resume_id)
    stmt = (
        _result_select(MatchFirstSeen.first_matched_at)
        .join(
            MatchFirstSeen,
            (MatchFirstSeen.run_id == MatchResult.run_id)
            & (MatchFirstSeen.job_id == MatchResult.job_id),
        )
        .where(MatchFirstSeen.resume_id == resume_id, MatchFirstSeen.first_matched_on == day)
    )
    if remote:
        stmt = stmt.where(Job.workplace_type == "remote")
    stmt = stmt.order_by(MatchResult.tier, MatchResult.score.desc(), MatchResult.job_id)
    total, items = _page(session, stmt, page, page_size)
    return {"day": day, "total": total, "page": page, "page_size": page_size, "items": items}
