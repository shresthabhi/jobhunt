"""/feed/jobs: the integration point for downstream services (user onboarding, resume matching).

A consumer keeps its own copy of the jobs it cares about and syncs it incrementally:

    GET /feed/jobs                         -> first page (oldest changes first) + next_cursor
    GET /feed/jobs?cursor=<next_cursor>    -> the following page; repeat until has_more is false
    ...later: call again with the last next_cursor to receive only what changed since.

Each item is the full current state of a job (description included unless
include_description=false). `is_active=false` means the job was closed: drop it from matching.
A job appears again every time it changes (created, edited, closed, reopened), never just
because a scrape saw it again. Consumers must upsert on `id` (idempotent).

Ordering is (updated_at, id), stamped at commit time by storage.persist_company. Rows changed
in the last SETTLE_S seconds are held back so a slow concurrent commit can never be skipped.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from jobhunt.db import get_session
from jobhunt.models import Job
from jobhunt.schemas import JobSummary
from jobhunt.util import utcnow

router = APIRouter(tags=["feed"])
SETTLE_S = 60


class FeedItem(JobSummary):
    """Full current state of one job; `updated_at` is its position in the feed. Same fields as
    GET /jobs/{id} minus the per-request extras (stored-file listing, search snippet)."""

    snippet: None = Field(None, exclude=True)
    posted_date_raw: str | None
    closing_date_raw: str | None
    description_text: str | None
    description_html: str | None  # scraped HTML: sanitize before rendering
    source_url: str | None
    attachments: list | None


class FeedPage(BaseModel):
    items: list[FeedItem]
    next_cursor: str | None  # pass back as ?cursor= ; None until the first item has been returned
    has_more: bool  # true = call again right away; false = caught up, poll again later


def encode_cursor(updated_at: datetime, job_pk: int) -> str:
    return base64.urlsafe_b64encode(f"{updated_at.isoformat()}|{job_pk}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        ts, pk = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(ts), int(pk)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, "invalid cursor") from e


@router.get("/feed/jobs", response_model=FeedPage)
def job_feed(
    cursor: str | None = None,
    since: datetime | None = Query(None, description="start point for a first sync (UTC)"),
    limit: int = Query(500, ge=1, le=2000),
    include_description: bool = True,
    active_only: bool = Query(
        False, description="skip closed jobs: for one-off snapshots only (a sync needs closures)"
    ),
    session: Session = Depends(get_session),
) -> FeedPage:
    stmt = select(Job).where(
        Job.updated_at.is_not(None), Job.updated_at <= utcnow() - timedelta(seconds=SETTLE_S)
    )
    if cursor:
        ts, pk = decode_cursor(cursor)
        stmt = stmt.where(or_(Job.updated_at > ts, and_(Job.updated_at == ts, Job.id > pk)))
    elif since is not None:
        if since.tzinfo is not None:
            since = since.astimezone(UTC).replace(tzinfo=None)  # stored as naive UTC
        stmt = stmt.where(Job.updated_at >= since)
    if active_only:
        stmt = stmt.where(Job.is_active.is_(True))
    rows = list(session.scalars(stmt.order_by(Job.updated_at, Job.id).limit(limit + 1)))
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for j in rows:
        item = FeedItem.model_validate(j)
        if not include_description:
            item.description_text = item.description_html = None
        items.append(item)
    next_cursor = encode_cursor(rows[-1].updated_at, rows[-1].id) if rows else cursor
    return FeedPage(items=items, next_cursor=next_cursor, has_more=has_more)
