"""/resumes: upload a resume, extract it with the LLM on request, read the stored result back."""

from __future__ import annotations

import hashlib
import logging
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from jobhunt.db import get_session
from jobhunt.models import ResumeProfile
from jobhunt.resume.compute import compute
from jobhunt.resume.extract import MEDIA_TYPES, extract
from jobhunt.resume.schema import SCHEMA_VERSION
from jobhunt.settings import get_settings

log = logging.getLogger(__name__)
router = APIRouter(tags=["resumes"])

MAX_BYTES = 10 * 1024 * 1024


def _out(p: ResumeProfile, *, full: bool = True) -> dict:
    out = {
        "id": p.id,
        "filename": p.filename,
        "is_test": p.is_test,
        "status": p.status,
        "error": p.error,
        "model": p.model,
        "schema_version": p.schema_version,
        "input_tokens": p.input_tokens,
        "output_tokens": p.output_tokens,
        "reasoning_tokens": p.reasoning_tokens,
        "cost_usd": p.cost_usd,
        "duration_s": p.duration_s,
        "created_at": p.created_at,
        "extracted_at": p.extracted_at,
        "name": ((p.parsed or {}).get("facts") or {}).get("contact", {}).get("name"),
        "headline": ((p.parsed or {}).get("inferred") or {}).get("headline"),
    }
    if full:
        out["parsed"] = p.parsed
        out["computed"] = p.computed
    return out


@router.post("/resumes")
async def upload_resume(
    file: UploadFile,
    is_test: bool = Form(True),
    session: Session = Depends(get_session),
) -> dict:
    ext = Path(file.filename or "").suffix.lower()
    media_type = MEDIA_TYPES.get(ext)
    if not media_type:
        raise HTTPException(415, f"Upload a {', '.join(MEDIA_TYPES)} file")
    content = await file.read()
    if not content:
        raise HTTPException(400, "The file is empty")
    if len(content) > MAX_BYTES:
        raise HTTPException(413, "The file is over 10 MB")

    settings = get_settings()
    sha = hashlib.sha256(content).hexdigest()
    rel = Path("resumes") / f"{sha}{ext}"
    dest = settings.data_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        dest.write_bytes(content)

    profile = ResumeProfile(
        filename=file.filename or rel.name,
        is_test=is_test,
        file_sha256=sha,
        file_path=str(rel),
        media_type=media_type,
        status="uploaded",
        created_at=datetime.now(UTC).replace(tzinfo=None),
    )
    session.add(profile)
    session.commit()
    return _out(profile)


@router.post("/resumes/{profile_id}/extract")
async def extract_resume(profile_id: int, session: Session = Depends(get_session)) -> dict:
    """Run the LLM on a stored resume. Running it again replaces the previous result."""
    profile = session.get(ResumeProfile, profile_id)
    if not profile:
        raise HTTPException(404, "No such resume")
    path = get_settings().data_dir / profile.file_path
    if not path.exists():
        raise HTTPException(410, "The uploaded file is no longer on disk")

    # recorded first so the list shows it while the call runs (it takes ~20-30 s)
    profile.status, profile.error = "extracting", None
    session.commit()

    started = time.monotonic()
    try:
        result = await extract(path.read_bytes(), profile.media_type)
    except Exception as e:  # the row records the failure; the UI shows it
        log.exception("resume extraction failed: %s", profile.filename)
        profile.status, profile.error = "failed", f"{type(e).__name__}: {e}"
        profile.model = get_settings().resume_model
    else:
        profile.status = "ok"
        profile.model = result.model
        profile.schema_version = SCHEMA_VERSION
        profile.parsed = result.parsed.model_dump(mode="json")
        profile.computed = compute(result.parsed.facts).model_dump(mode="json")
        profile.input_tokens, profile.output_tokens = result.input_tokens, result.output_tokens
        profile.reasoning_tokens, profile.cost_usd = result.reasoning_tokens, result.cost_usd
    profile.duration_s = round(time.monotonic() - started, 1)
    profile.extracted_at = datetime.now(UTC).replace(tzinfo=None)
    session.commit()
    return _out(profile)


@router.get("/resumes")
def list_resumes(
    is_test: bool | None = Query(None, description="true = only test, false = only real"),
    session: Session = Depends(get_session),
) -> list[dict]:
    q = select(ResumeProfile).order_by(ResumeProfile.id.desc())
    if is_test is not None:
        q = q.where(ResumeProfile.is_test.is_(is_test))
    rows = session.scalars(q).all()
    return [_out(p, full=False) for p in rows]


@router.get("/resumes/{profile_id}")
def get_resume(profile_id: int, session: Session = Depends(get_session)) -> dict:
    p = session.get(ResumeProfile, profile_id)
    if not p:
        raise HTTPException(404, "No such resume")
    return _out(p)


@router.get("/resumes/{profile_id}/file")
def resume_file(profile_id: int, session: Session = Depends(get_session)) -> FileResponse:
    """The original upload, shown in the browser (PDF or plain text only, never HTML)."""
    p = session.get(ResumeProfile, profile_id)
    if not p:
        raise HTTPException(404, "No such resume")
    path = get_settings().data_dir / p.file_path
    if not path.exists():
        raise HTTPException(410, "The uploaded file is no longer on disk")
    return FileResponse(
        path, media_type=p.media_type, filename=p.filename, content_disposition_type="inline"
    )


class ResumePatch(BaseModel):
    is_test: bool


@router.patch("/resumes/{profile_id}")
def update_resume(
    profile_id: int, body: ResumePatch, session: Session = Depends(get_session)
) -> dict:
    p = session.get(ResumeProfile, profile_id)
    if not p:
        raise HTTPException(404, "No such resume")
    p.is_test = body.is_test
    session.commit()
    return _out(p)
