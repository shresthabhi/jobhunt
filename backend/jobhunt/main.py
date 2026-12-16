"""FastAPI app. Run with `make backend` (http://localhost:8427/docs for the interactive API)."""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobhunt.api import admin, analytics, feed, jobs, matches, resumes, scheduler, scrape_health
from jobhunt.db import SessionLocal, get_session
from jobhunt.matching import launcher as match_launcher
from jobhunt.models import Company, Job
from jobhunt.settings import get_settings

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    # match recovery only marks dead runs failed (never starts one), so it runs regardless of
    # auto_resume
    try:
        with SessionLocal() as s:
            match_launcher.recover(s)
    except Exception:  # noqa: BLE001 - never block start-up
        log.exception("match run recovery failed")
    scheduler.start(queue=settings.scheduler_enabled, recovery=settings.auto_resume)
    yield
    scheduler.stop()


app = FastAPI(title="jobhunt", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(jobs.router)
app.include_router(feed.router)
app.include_router(admin.router)
app.include_router(analytics.router)
app.include_router(scrape_health.router)
app.include_router(resumes.router)
app.include_router(matches.router)


@app.get("/health")
def health(session: Session = Depends(get_session)) -> dict:
    return {
        "status": "ok",
        "companies": session.scalar(select(func.count(Company.id))),
        "jobs": session.scalar(select(func.count(Job.id))),
        "active_jobs": session.scalar(select(func.count(Job.id)).where(Job.is_active.is_(True))),
    }
