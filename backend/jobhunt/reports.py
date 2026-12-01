"""Run reports written to disk after a scrape (for people and spreadsheets, not for the API).

data/scrape/new_jobs/run_{id}.csv            jobs first seen in that run
data/discovery/adapter_coverage.csv          one row per company: adapter, status, job count
"""

from __future__ import annotations

import csv
import logging

from sqlalchemy import select

from jobhunt.adapters.registry import adapter_for
from jobhunt.adapters.runner import company_ref
from jobhunt.db import SessionLocal
from jobhunt.models import Company, NewJobEvent
from jobhunt.models import Job as JobRow
from jobhunt.settings import get_settings

log = logging.getLogger("jobhunt.reports")

COVERAGE_COLUMNS = [
    "company_name", "sector", "discovery_status", "detected_platform", "adapter", "status",
    "jobs_returned", "last_success_at", "error", "note", "duration_s", "checked_at",
]  # fmt: skip


def write_new_jobs_csv(run_id: int) -> None:
    out_dir = get_settings().data_dir / "scrape" / "new_jobs"
    out_dir.mkdir(parents=True, exist_ok=True)
    cols = ["company_name", "role_title", "location_raw", "posted_date", "apply_url", "source_url",
            "files_dir"]  # fmt: skip
    with SessionLocal() as s:
        q = (
            select(JobRow)
            .join(NewJobEvent, NewJobEvent.job_pk == JobRow.id)
            .where(NewJobEvent.run_id == run_id)
            .order_by(JobRow.company_name, JobRow.role_title)
        )
        jobs = list(s.scalars(q))
    path = out_dir / f"run_{run_id}.csv"
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for j in jobs:
            w.writerow([getattr(j, c) for c in cols])
    log.info("new jobs this run: %d -> %s", len(jobs), path)


def write_coverage_csv() -> None:
    """adapter_coverage.csv for ALL companies, from the DB + latest per-company results."""
    data = get_settings().data_dir
    disc = {}
    disc_csv = data / "discovery" / "discovery_results.csv"
    if disc_csv.exists():
        with disc_csv.open() as f:
            disc = {r["company_name"]: r for r in csv.DictReader(f)}
    rows = []
    with SessionLocal() as s:
        for c in s.scalars(select(Company).order_by(Company.name)):
            d = disc.get(c.name, {})
            ref = company_ref(c)
            a = adapter_for(ref)
            note = c.last_note
            ran = c.last_run_at is not None and c.adapter_tag is not None
            rows.append({
                "company_name": c.name,
                "sector": c.sector,
                "discovery_status": d.get("status"),
                "detected_platform": ref.platform,
                "adapter": a.name if a else None,
                "status": c.status if ran else ("NOT_RUN" if a else "NO_ADAPTER"),
                "jobs_returned": c.last_job_count if ran and c.status == "OK" else None,
                "last_success_at": c.last_success_at.isoformat(timespec="seconds") if c.last_success_at else None,
                "error": c.error if ran else d.get("error"),
                "note": note,
                "duration_s": None,
                "checked_at": c.last_run_at.isoformat(timespec="seconds") if c.last_run_at else None,
            })  # fmt: skip
    out = data / "discovery" / "adapter_coverage.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COVERAGE_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    log.info("wrote %s (%d rows)", out, len(rows))
