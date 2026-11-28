"""/jobs: search + filters, detail, tracking updates, stored files, facets, CSV export."""

from __future__ import annotations

import csv
import io
import mimetypes
from collections.abc import Iterator
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobhunt.api.query import (
    JobFilters,
    apply_sort,
    build_job_query,
    count,
    job_filters,
    snippets,
)
from jobhunt.db import get_session
from jobhunt.models import Company, Job
from jobhunt.schemas import JobDetail, JobFile, JobPage, JobPatch, JobSummary
from jobhunt.settings import get_settings

router = APIRouter(tags=["jobs"])

# Scraped HTML/SVG/JS must never run on the API's origin: serve those files as plain text.
_ACTIVE_TYPES = {".html", ".htm", ".xhtml", ".svg", ".js", ".mjs", ".xml"}


@router.get("/jobs", response_model=JobPage)
def list_jobs(
    f: JobFilters = Depends(job_filters),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_session),
) -> dict:
    stmt, rank, match_expr = build_job_query(session, f)
    total = count(session, stmt)
    rows = list(
        session.scalars(apply_sort(stmt, f, rank).offset((page - 1) * page_size).limit(page_size))
    )
    snips = snippets(session, [j.id for j in rows], match_expr)
    items = []
    for j in rows:
        item = JobSummary.model_validate(j)
        item.snippet = snips.get(j.id)
        items.append(item)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/jobs/facets")
def job_facets(
    include_closed: bool = False, session: Session = Depends(get_session)
) -> dict[str, list[dict]]:
    """Values (with job counts) for the filter dropdowns. `null` = not stated on the source."""
    base = [] if include_closed else [Job.is_active.is_(True)]

    def group(col, limit: int | None = None) -> list[dict]:
        n = func.count(Job.id)
        q = select(col, n).where(*base).group_by(col).order_by(n.desc(), col)
        if limit:
            q = q.limit(limit)
        return [{"value": v, "count": c} for v, c in session.execute(q)]

    return {
        "country": group(Job.country),
        "city": group(Job.city, 100),
        "workplace": group(Job.workplace_type),
        "employment_type": group(Job.employment_type),
        "platform": group(Job.source_platform),
        "status": group(Job.track_status),
        "company": group(Job.company_name),
    }


@router.get("/jobs/{job_pk}", response_model=JobDetail)
def get_job(job_pk: int, session: Session = Depends(get_session)) -> JobDetail:
    job = session.get(Job, job_pk)
    if job is None:
        raise HTTPException(404, "job not found")
    out = JobDetail.model_validate(job)
    company = session.get(Company, job.company_id)
    if company is not None:
        out.company_careers_url = company.careers_url
        out.company_sector = company.sector
    folder = _job_dir(job)
    if folder is not None and folder.is_dir():
        out.files = [
            JobFile(name=str(p.relative_to(folder)), size=p.stat().st_size)
            for p in sorted(folder.rglob("*"))
            if p.is_file()
        ]
    return out


@router.patch("/jobs/{job_pk}", response_model=JobDetail)
def update_job(job_pk: int, patch: JobPatch, session: Session = Depends(get_session)) -> JobDetail:
    job = session.get(Job, job_pk)
    if job is None:
        raise HTTPException(404, "job not found")
    sent = patch.model_fields_set
    if "track_status" in sent:
        if patch.track_status is None:
            raise HTTPException(422, "track_status cannot be null")
        job.track_status = patch.track_status
    if "notes" in sent:
        job.notes = patch.notes
    if "applied_on" in sent:
        job.applied_on = patch.applied_on
    session.commit()
    return get_job(job_pk, session)


@router.get("/jobs/{job_pk}/files/{name:path}")
def get_job_file(job_pk: int, name: str, session: Session = Depends(get_session)):
    job = session.get(Job, job_pk)
    folder = _job_dir(job) if job is not None else None
    if folder is None:
        raise HTTPException(404, "job not found")
    path = (folder / name).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise HTTPException(404, "file not found")
    headers = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"}
    if path.suffix.lower() in _ACTIVE_TYPES:
        return FileResponse(path, media_type="text/plain; charset=utf-8", headers=headers)
    media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media, headers=headers)


def _job_dir(job: Job):
    if not job.files_dir:
        return None
    return get_settings().data_dir / job.files_dir


# ---------------------------------------------------------------- export

EXPORT_COLUMNS = [
    "id", "company_name", "job_id", "role_title", "department", "team", "posted_date",
    "posted_date_raw", "closing_date", "location_raw", "city", "state", "country",
    "workplace_type", "employment_type", "experience_raw", "experience_min_years",
    "experience_max_years", "salary_raw", "salary_min", "salary_max", "salary_currency",
    "salary_period", "apply_url", "source_platform", "source_url", "first_seen_at",
    "last_seen_at", "is_active", "track_status", "applied_on", "notes",
]  # fmt: skip


@router.get("/export")
def export_csv(
    f: JobFilters = Depends(job_filters),
    include_description: bool = False,
    session: Session = Depends(get_session),
) -> StreamingResponse:
    """Every job matching the same filters as GET /jobs (no paging), as CSV. Unknown = empty."""
    stmt, rank, _ = build_job_query(session, f)
    stmt = apply_sort(stmt, f, rank)
    cols = EXPORT_COLUMNS + (["description_text"] if include_description else [])

    def rows() -> Iterator[str]:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        for job in session.scalars(stmt.execution_options(yield_per=500)):
            w.writerow(["" if (v := getattr(job, c)) is None else v for c in cols])
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate()
        yield buf.getvalue()

    filename = f"jobs-{date.today():%Y%m%d}.csv"
    return StreamingResponse(
        rows(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
