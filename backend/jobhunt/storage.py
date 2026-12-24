"""Phase 3 storage: jobs table + per-job folders + new/closed tracking.

Folder layout (relative to data_dir):
    jobs/{company_slug}/{job_dir}/job.json            all normalised fields + tracking timestamps
                                  description.txt     plain text (only if the source had one)
                                  description.html    original HTML (only if the source had one)
                                  raw_response.json   unmodified source record(s) for this job
                                  page.html           rendered/fetched page (HTML-scraped jobs)
                                  (attachments: one shared copy in data/attachments/, see attachments.py)

updated_at: set when a job is created, its content changes, it closes or it reopens; NOT when it
is merely seen again. GET /feed/jobs pages through jobs by (updated_at, id) so a downstream
service (resume matching) can sync only what changed.

Closing rule: jobs missing from a run are marked is_active=False only when that company's fetch
succeeded AND was complete (adapter not flagged partial) AND didn't collapse to <50% of the jobs
active before (a sudden collapse is more likely a broken fetch than mass closures).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

from jobhunt.adapters.base import CompanyRef, Job, RawJob
from jobhunt.db import SessionLocal
from jobhunt.models import Company, NewJobEvent
from jobhunt.models import Job as JobRow
from jobhunt.settings import get_settings
from jobhunt.util import utcnow

log = logging.getLogger("jobhunt.storage")

# Normalised fields copied onto the DB row on every run.
SOURCE_FIELDS = [
    "role_title", "department", "team", "posted_date", "posted_date_raw", "closing_date",
    "closing_date_raw", "location_raw", "city", "state", "country", "workplace_type",
    "employment_type", "experience_raw", "experience_min_years", "experience_max_years",
    "salary_raw", "salary_min", "salary_max", "salary_currency", "salary_period",
    "description_text", "description_html", "apply_url", "source_platform", "source_url",
]  # fmt: skip
# Filled from a per-job detail request that an adapter may skip in a run (rate limits, caps):
# an empty value never replaces one already stored.
KEEP_IF_MISSING = {
    "description_text", "description_html", "posted_date", "closing_date", "closing_date_raw",
}  # fmt: skip
COLLAPSE_RATIO = 0.5
COLLAPSE_MIN_ACTIVE = 10


def job_dir_name(job_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", job_id).strip("._")[:80]
    if safe != job_id or not safe:
        safe = f"{safe or 'job'}-{hashlib.sha1(job_id.encode()).hexdigest()[:8]}"
    return safe


def job_folder(company_slug: str, job_id: str) -> Path:
    return get_settings().data_dir / "jobs" / company_slug / job_dir_name(job_id)


def content_hash(job: Job) -> str:
    payload = job.model_dump(mode="json", exclude={"attachments"})
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


@dataclass
class PersistResult:
    new: int = 0
    updated: int = 0
    unchanged: int = 0
    reactivated: int = 0  # closed jobs seen again (reopened)
    continuing: int = 0  # open jobs seen again (each seen-again job is continuing or reactivated)
    listing_only: int = 0  # jobs stored from the listing alone (no detail request this run)
    closed: int = 0
    duplicates: int = 0
    closing_skipped: str | None = None
    new_ids: list[str] = field(default_factory=list)


def _write_files(folder: Path, job: Job, raw: RawJob, row: JobRow) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    doc = job.model_dump(mode="json")
    doc.update(
        db_id=row.id,
        first_seen_at=row.first_seen_at.isoformat(timespec="seconds"),
        last_seen_at=row.last_seen_at.isoformat(timespec="seconds"),
        is_active=row.is_active,
        attachments=row.attachments or [],
    )
    (folder / "job.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False))
    for name, value in (  # row values: storage may have kept an earlier description
        ("description.txt", row.description_text),
        ("description.html", row.description_html),
    ):
        p = folder / name
        if value:
            p.write_text(value)
        elif p.exists():
            p.unlink()  # source no longer has it: don't leave a stale copy
    (folder / "raw_response.json").write_text(
        json.dumps(
            {"listing": raw.listing, "detail": raw.detail},
            indent=1,
            ensure_ascii=False,
            default=str,
        )
    )
    if raw.page_html:
        (folder / "page.html").write_text(raw.page_html)


def _touch_job_json(data_dir: Path, row: JobRow) -> None:
    """Refresh tracking fields and any filled-in posting date in the existing job.json."""
    path = data_dir / row.files_dir / "job.json" if row.files_dir else None
    if path is None or not path.exists():
        return
    doc = json.loads(path.read_text())
    doc.update(
        last_seen_at=row.last_seen_at.isoformat(timespec="seconds"),
        is_active=True,
        posted_date=row.posted_date.isoformat() if row.posted_date else None,
        posted_date_raw=row.posted_date_raw,
    )
    doc.pop("closed_detected_at", None)
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False))


def persist_company(
    company_id: int,
    ref: CompanyRef,
    jobs: list[Job],
    raws: list[RawJob],
    run_id: int,
    complete: bool,
    attachments: dict[str, list[dict]] | None = None,
) -> PersistResult:
    """Upsert one company's jobs (deduped on company_name + job_id) and close missing ones."""
    res = PersistResult()
    now = utcnow()
    data_dir = get_settings().data_dir
    attachments = attachments or {}
    with SessionLocal() as s:
        existing = {
            r.job_id: r for r in s.scalars(select(JobRow).where(JobRow.company_name == ref.name))
        }
        active_before = sum(1 for r in existing.values() if r.is_active)
        seen: set[str] = set()
        touched: list[JobRow] = []  # rows whose updated_at moves (see module docstring)
        for job, raw in zip(jobs, raws, strict=True):
            if job.job_id in seen:
                res.duplicates += 1
                continue
            seen.add(job.job_id)
            res.listing_only += raw.listing_only
            h = content_hash(job)
            row = existing.get(job.job_id)
            is_new = row is None
            if is_new:
                row = JobRow(
                    company_id=company_id,
                    company_name=ref.name,
                    job_id=job.job_id,
                    first_seen_at=now,
                    last_seen_at=now,
                    is_active=True,
                )
                s.add(row)
                touched.append(row)
                res.new += 1
                res.new_ids.append(job.job_id)
            else:
                reopened = not row.is_active
                if reopened:
                    res.reactivated += 1
                    touched.append(row)  # reopened: downstream consumers must hear about it
                else:
                    res.continuing += 1
                if raw.listing_only:
                    # Keep stored detail fields. A listing can supply a previously missing date,
                    # or the new posting date of a job that was closed and is listed again.
                    listed = raw.listing_posted_date or job.posted_date
                    if listed is not None and (
                        (row.posted_date is None and raw.listing_posted_date is not None)
                        or (reopened and row.posted_date is not None and listed > row.posted_date)
                    ):
                        row.posted_date = listed
                        row.posted_date_raw = job.posted_date_raw
                        saved = Job(
                            job_id=row.job_id,
                            company_name=row.company_name,
                            **{f: getattr(row, f) for f in SOURCE_FIELDS},
                        )
                        row.content_hash = content_hash(saved)
                        res.updated += 1
                        if row.is_active:
                            touched.append(row)
                    else:
                        res.unchanged += 1
                    row.last_seen_at = now
                    row.is_active = True
                    _touch_job_json(data_dir, row)
                    continue
                if row.content_hash == h:
                    res.unchanged += 1
                else:
                    res.updated += 1
                    touched.append(row)
                row.last_seen_at = now
                row.is_active = True
            for f in SOURCE_FIELDS:
                val = getattr(job, f)
                if val is None and f in KEEP_IF_MISSING and not is_new:
                    continue
                setattr(row, f, val)
            row.content_hash = h
            if job.job_id in attachments:
                row.attachments = attachments[job.job_id]
            folder = job_folder(ref.slug, job.job_id)
            row.files_dir = str(folder.relative_to(data_dir))
            s.flush()
            if is_new:
                s.add(NewJobEvent(run_id=run_id, job_pk=row.id, created_at=now))
            _write_files(folder, job, raw, row)

        missing = [r for jid, r in existing.items() if r.is_active and jid not in seen]
        if missing:
            if not complete:
                res.closing_skipped = "adapter result marked partial"
            elif (
                active_before >= COLLAPSE_MIN_ACTIVE and len(seen) < active_before * COLLAPSE_RATIO
            ):
                res.closing_skipped = (
                    f"fetched {len(seen)} vs {active_before} active before (<{COLLAPSE_RATIO:.0%}); "
                    "looks like a broken fetch, not closures"
                )
            else:
                for r in missing:
                    r.is_active = False
                    touched.append(r)
                    res.closed += 1
                    folder = data_dir / r.files_dir if r.files_dir else None
                    if folder and (folder / "job.json").exists():
                        doc = json.loads((folder / "job.json").read_text())
                        doc.update(
                            is_active=False, closed_detected_at=now.isoformat(timespec="seconds")
                        )
                        (folder / "job.json").write_text(
                            json.dumps(doc, indent=1, ensure_ascii=False)
                        )
        if res.closing_skipped:
            log.warning(
                "%s: %d jobs not seen but NOT closed: %s",
                ref.name,
                len(missing),
                res.closing_skipped,
            )
        company = s.get(Company, company_id)
        company.last_job_count = len(seen)
        # Stamp at the very end, after a flush has taken SQLite's write lock: no other writer can
        # commit in between, so the feed's (updated_at, id) order matches commit order.
        s.flush()
        stamp = utcnow()
        for r in touched:
            r.updated_at = stamp
        s.commit()
    return res
