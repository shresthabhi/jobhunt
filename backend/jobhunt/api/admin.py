"""/companies, /runs, /scrape, /schedule."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from jobhunt import checkpoint, live
from jobhunt.adapters.registry import ADAPTERS
from jobhunt.api import launcher, scheduler
from jobhunt.db import get_session
from jobhunt.models import Company, CompanyRun, Job, RunError, ScrapeRun
from jobhunt.schemas import (
    CompanyDetail,
    CompanyOut,
    CompanyRunOut,
    RunDetail,
    RunErrorOut,
    RunOut,
    ScheduleOut,
    ScrapeRequest,
    ScrapeStatus,
)
from jobhunt.settings import get_settings

router = APIRouter()


# ---------------------------------------------------------------- companies


def _active_counts(session: Session) -> dict[int, int]:
    q = select(Job.company_id, func.count(Job.id)).where(Job.is_active.is_(True))
    return dict(session.execute(q.group_by(Job.company_id)).all())


@router.get("/companies", response_model=list[CompanyOut], tags=["companies"])
def list_companies(
    status: list[str] = Query([]),
    adapter: list[str] = Query([]),
    q: str | None = None,
    session: Session = Depends(get_session),
) -> list[CompanyOut]:
    stmt = select(Company).order_by(Company.name)
    if status:
        stmt = stmt.where(Company.status.in_(status))
    if adapter:
        stmt = stmt.where(Company.adapter_tag.in_(adapter))
    if q:
        pat = f"%{q}%"
        stmt = stmt.where(or_(Company.name.ilike(pat), Company.sector.ilike(pat)))
    counts = _active_counts(session)
    out = []
    for c in session.scalars(stmt):
        item = CompanyOut.model_validate(c)
        item.active_jobs = counts.get(c.id, 0)
        out.append(item)
    return out


@router.get("/companies/{company_id}", response_model=CompanyDetail, tags=["companies"])
def get_company(company_id: int, session: Session = Depends(get_session)) -> CompanyDetail:
    c = session.get(Company, company_id)
    if c is None:
        raise HTTPException(404, "company not found")
    out = CompanyDetail.model_validate(c)
    out.active_jobs = _active_counts(session).get(c.id, 0)
    errs = session.scalars(
        select(RunError)
        .where(RunError.company_name == c.name)
        .order_by(RunError.id.desc())
        .limit(10)
    )
    out.recent_errors = [RunErrorOut.model_validate(e) for e in errs]
    return out


# ---------------------------------------------------------------- runs + scrape


@router.get("/runs", response_model=list[RunOut], tags=["runs"])
def list_runs(
    limit: int = Query(50, ge=1, le=500),
    kind: str | None = None,
    session: Session = Depends(get_session),
) -> list[ScrapeRun]:
    stmt = select(ScrapeRun).order_by(ScrapeRun.id.desc()).limit(limit)
    if kind:
        stmt = stmt.where(ScrapeRun.kind == kind)
    return list(session.scalars(stmt))


@router.get("/runs/{run_id}", response_model=RunDetail, tags=["runs"])
def get_run(run_id: int, session: Session = Depends(get_session)) -> RunDetail:
    run = session.get(ScrapeRun, run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    out = RunDetail.model_validate(run)
    errs = session.scalars(select(RunError).where(RunError.run_id == run_id).order_by(RunError.id))
    out.errors = [RunErrorOut.model_validate(e) for e in errs]
    companies = session.scalars(
        select(CompanyRun).where(CompanyRun.run_id == run_id).order_by(CompanyRun.company_name)
    )
    out.companies = [CompanyRunOut.model_validate(c) for c in companies]
    return out


def _status(session: Session, message: str | None = None) -> ScrapeStatus:
    pid, started = launcher.child()
    run = launcher.active_run(session)
    return ScrapeStatus(
        running=pid is not None or run is not None,
        pid=pid,
        started_at=started or (run.started_at if run else None),
        run=RunOut.model_validate(run) if run else None,
        log_file=str(launcher.log_file()),
        message=message,
    )


@router.get("/scrape/live", tags=["runs"])
def scrape_live(run_id: int | None = None, session: Session = Depends(get_session)) -> dict:
    """Per-company progress of a scrape run: the running one by default, else the latest.

    `source` says where the detail came from: "live" (snapshot the scrape process refreshes
    every second, including companies in flight), "log" (rebuilt from scrape.log: finished
    companies only), or "none" (only the run totals are known)."""
    if run_id is not None:
        run = session.get(ScrapeRun, run_id)
        if run is None:
            raise HTTPException(404, "run not found")
    else:
        run = launcher.active_run(session) or session.scalar(
            select(ScrapeRun).where(ScrapeRun.kind == "scrape").order_by(ScrapeRun.id.desc())
        )
    if run is None:
        return {"run": None, "source": "none", "state": None, "running": False}
    state = live.read_snapshot(run.id) or live.from_log(run.id, run.started_at, run.finished_at)
    pid, _ = launcher.child()
    running = checkpoint.is_alive(run)
    if state and state.get("source") == "live" and state.get("stale"):
        running = False
    return {
        "run": RunOut.model_validate(run).model_dump(mode="json"),
        "source": state["source"] if state else "none",
        "state": state,
        "running": running,
        "api_child_pid": pid,
    }


@router.get("/scrape", response_model=ScrapeStatus, tags=["runs"])
def scrape_status(session: Session = Depends(get_session)) -> ScrapeStatus:
    return _status(session)


@router.post("/scrape", response_model=ScrapeStatus, status_code=202, tags=["runs"])
def start_scrape(
    req: ScrapeRequest | None = None, session: Session = Depends(get_session)
) -> ScrapeStatus:
    """Start a scrape in the background (all companies, or the named ones / adapters).
    Poll GET /scrape or GET /runs for progress. 409 if a scrape is already running."""
    req = req or ScrapeRequest()
    if req.companies:
        known = set(session.scalars(select(Company.name).where(Company.name.in_(req.companies))))
        if missing := [c for c in req.companies if c not in known]:
            raise HTTPException(422, f"unknown companies: {missing}")
    names = {a.name for a in ADAPTERS}
    if bad := [a for a in req.adapters if a not in names]:
        raise HTTPException(422, f"unknown adapters: {bad}; known: {sorted(names)}")
    try:
        launcher.start(
            session,
            trigger="api",
            companies=req.companies,
            adapters=req.adapters,
            concurrency=req.concurrency,
        )
    except launcher.AlreadyRunning as e:
        raise HTTPException(409, str(e)) from e
    return _status(session, "scrape started")


@router.post("/runs/{run_id}/resume", response_model=ScrapeStatus, status_code=202, tags=["runs"])
def resume_run(run_id: int, session: Session = Depends(get_session)) -> ScrapeStatus:
    """Continue an interrupted or failed run with only the companies it hadn't finished.
    (Interrupted runs are resumed automatically within a minute while the API runs.)"""
    try:
        launcher.resume(session, run_id)
    except checkpoint.NotResumable as e:
        raise HTTPException(409, str(e)) from e
    except launcher.AlreadyRunning as e:
        raise HTTPException(409, str(e)) from e
    return _status(session, f"run {run_id} resumed")


@router.post("/runs/{run_id}/cancel", response_model=RunOut, tags=["runs"])
def cancel_run(run_id: int, session: Session = Depends(get_session)) -> ScrapeRun:
    """Stop a run for good: it is marked 'cancelled' and never resumed."""
    try:
        launcher.cancel(session, run_id)
    except checkpoint.NotResumable as e:
        raise HTTPException(404, str(e)) from e
    session.refresh(run := session.get(ScrapeRun, run_id))
    return run


@router.get("/schedule", response_model=ScheduleOut, tags=["runs"])
def get_schedule() -> ScheduleOut:
    w = scheduler.window_config()
    q = scheduler.status()
    return ScheduleOut(
        enabled=get_settings().scheduler_enabled,
        window_start=w.start.strftime("%H:%M") if w else None,
        window_end=w.end.strftime("%H:%M") if w else None,
        chunk_minutes=w.chunk_minutes if w else None,
        timezone=str(w.tz) if w else None,
        next_run_at=scheduler.next_run(),
        due_now=q["due"],
        due_minutes=q["due_minutes"],
        skipped=q["skipped"],
        next_up=q["next"],
        lanes=q["lanes"],
    )
