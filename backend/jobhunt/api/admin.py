"""/companies, /runs, /scrape, /schedule, /saved-searches."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from jobhunt import live
from jobhunt.adapters.registry import ADAPTERS
from jobhunt.api import launcher, scheduler
from jobhunt.db import get_session
from jobhunt.models import Company, Job, RunError, SavedSearch, ScrapeRun
from jobhunt.schemas import (
    CompanyDetail,
    CompanyOut,
    RunDetail,
    RunErrorOut,
    RunOut,
    SavedSearchIn,
    SavedSearchOut,
    SavedSearchPatch,
    ScheduleOut,
    ScrapeRequest,
    ScrapeStatus,
)
from jobhunt.settings import get_settings
from jobhunt.util import utcnow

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
    running = run.status == "running" and run.started_at > utcnow() - launcher.STALE_AFTER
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


@router.get("/schedule", response_model=ScheduleOut, tags=["runs"])
def get_schedule() -> ScheduleOut:
    at, tz = scheduler.schedule_config()
    return ScheduleOut(
        enabled=get_settings().scheduler_enabled,
        daily_time=at,
        timezone=tz,
        next_run_at=scheduler.next_run(),
    )


# ---------------------------------------------------------------- saved searches


@router.get("/saved-searches", response_model=list[SavedSearchOut], tags=["saved searches"])
def list_saved(session: Session = Depends(get_session)) -> list[SavedSearch]:
    return list(session.scalars(select(SavedSearch).order_by(SavedSearch.name)))


@router.post(
    "/saved-searches", response_model=SavedSearchOut, status_code=201, tags=["saved searches"]
)
def create_saved(body: SavedSearchIn, session: Session = Depends(get_session)) -> SavedSearch:
    s = SavedSearch(name=body.name.strip(), filters=body.filters, created_at=utcnow())
    session.add(s)
    _commit_unique(session)
    return s


@router.patch("/saved-searches/{search_id}", response_model=SavedSearchOut, tags=["saved searches"])
def update_saved(
    search_id: int, body: SavedSearchPatch, session: Session = Depends(get_session)
) -> SavedSearch:
    s = session.get(SavedSearch, search_id)
    if s is None:
        raise HTTPException(404, "saved search not found")
    if body.name is not None:
        s.name = body.name.strip()
    if body.filters is not None:
        s.filters = body.filters
    _commit_unique(session)
    return s


@router.delete("/saved-searches/{search_id}", status_code=204, tags=["saved searches"])
def delete_saved(search_id: int, session: Session = Depends(get_session)) -> Response:
    s = session.get(SavedSearch, search_id)
    if s is None:
        raise HTTPException(404, "saved search not found")
    session.delete(s)
    session.commit()
    return Response(status_code=204)


def _commit_unique(session: Session) -> None:
    try:
        session.commit()
    except IntegrityError as e:
        session.rollback()
        raise HTTPException(409, "a saved search with that name already exists") from e
