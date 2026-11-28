"""FastAPI app. Run with `make backend` (http://localhost:8000/docs for the interactive API)."""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobhunt.api import admin, jobs, scheduler
from jobhunt.db import get_session
from jobhunt.models import Company, Job
from jobhunt.settings import get_settings

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if get_settings().scheduler_enabled:
        scheduler.start()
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
app.include_router(admin.router)


@app.get("/health")
def health(session: Session = Depends(get_session)) -> dict:
    return {
        "status": "ok",
        "companies": session.scalar(select(func.count(Company.id))),
        "jobs": session.scalar(select(func.count(Job.id))),
        "active_jobs": session.scalar(select(func.count(Job.id)).where(Job.is_active.is_(True))),
    }
