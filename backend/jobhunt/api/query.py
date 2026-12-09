"""Job filters shared by GET /jobs and GET /export.

Null handling: a filter on a field never matches jobs where that field is unknown (NULL), with
one exception: `experience` keeps jobs that state no experience requirement, because "not stated"
is not the same as "doesn't fit". Nothing is inferred to make a job match.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import Query
from pydantic import BaseModel
from sqlalchemy import Select, and_, bindparam, false, func, literal_column, not_, or_, select, text
from sqlalchemy.orm import Session

from jobhunt.models import Job, NewJobEvent
from jobhunt.settings import load_user_config

SortKey = Literal["relevance", "posted", "first_seen", "company", "title", "closing"]
HIT_START, HIT_END = "⟦", "⟧"  # ⟦ ⟧ mark matched words in snippets (plain text)
FTS_WEIGHTS = "10.0, 4.0, 2.0, 1.0, 1.0"  # title, company, department, location, description


class JobFilters(BaseModel):
    q: str | None = None
    company: list[str] = []
    company_id: list[int] = []
    platform: list[str] = []
    country: list[str] = []  # "unknown" = country not stated
    city: list[str] = []  # matches the parsed city or the raw location text
    workplace: list[str] = []  # remote / hybrid / onsite
    employment_type: list[str] = []
    include_closed: bool = False
    posted_within_days: int | None = None
    posted_after: date | None = None
    seen_after: datetime | None = None  # first seen after (for "new since last visit")
    run_id: int | None = None  # jobs first seen in this scrape run
    experience: float | None = None  # my years of experience
    has_salary: bool | None = None
    exclude: list[str] = []  # words that must not appear in the title
    profile: bool = False  # also apply the filters in config.yaml
    sort: SortKey | None = None
    order: Literal["asc", "desc"] = "desc"


def job_filters(
    q: str | None = None,
    company: list[str] = Query([]),
    company_id: list[int] = Query([]),
    platform: list[str] = Query([]),
    country: list[str] = Query([]),
    city: list[str] = Query([]),
    workplace: list[str] = Query([]),
    employment_type: list[str] = Query([]),
    include_closed: bool = False,
    posted_within_days: int | None = Query(None, ge=0),
    posted_after: date | None = None,
    seen_after: datetime | None = None,
    run_id: int | None = None,
    experience: float | None = Query(None, ge=0),
    has_salary: bool | None = None,
    exclude: list[str] = Query([]),
    profile: bool = False,
    sort: SortKey | None = None,
    order: Literal["asc", "desc"] = "desc",
) -> JobFilters:
    return JobFilters(**{k: v for k, v in locals().items()})


# ---------------------------------------------------------------- full-text query parsing

_TOKEN = re.compile(r'(-?)"([^"]+)"|(-?)(\S+)')


def parse_search(q: str) -> tuple[str | None, list[str]]:
    """User text -> (FTS5 MATCH expression for required terms, list of excluded terms).

    `python backend`  -> both words (prefix match: "python"* "backend"*)
    `"data engineer"` -> exact phrase;  `-sales` -> exclude;  `java OR kotlin` -> either.
    Every term is quoted, so FTS5 operators/punctuation typed by the user can't break the query.
    """
    parts: list[str] = []
    excluded: list[str] = []
    for m in _TOKEN.finditer(q):
        neg, phrase, neg2, word = m[1] or m[3], m[2], m[3], m[4]
        if word == "OR" and not neg2:
            if parts and parts[-1] != "OR":
                parts.append("OR")
            continue
        term = (phrase or word or "").replace('"', "").strip()
        term = re.sub(r"[^\w\s+#.-]", " ", term).strip()
        if not term:
            continue
        if neg:
            excluded.append(term)
            continue
        quoted = f'"{term}"'
        parts.append(quoted if phrase or not term[-1].isalnum() else quoted + "*")
    while parts and parts[-1] == "OR":
        parts.pop()
    while parts and parts[0] == "OR":
        parts.pop(0)
    return (" ".join(parts) or None), excluded


def _fts_available(session: Session) -> bool:
    if session.get_bind().dialect.name != "sqlite":
        return False
    return bool(
        session.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs_fts'")
        ).first()
    )


def _fts_ids(expr: str):
    return (
        select(literal_column("rowid"))
        .select_from(text("jobs_fts"))
        .where(text("jobs_fts MATCH :m").bindparams(bindparam("m", expr, unique=True)))
    )


def _like_any(term: str):
    pat = f"%{term}%"
    return or_(
        Job.role_title.ilike(pat),
        Job.company_name.ilike(pat),
        Job.department.ilike(pat),
        Job.location_raw.ilike(pat),
        Job.description_text.ilike(pat),
    )


# ---------------------------------------------------------------- query building


def _profile_clauses(fts: bool) -> list:
    """config.yaml `filters` -> SQL. Keywords are matched against the job title."""
    cfg = (load_user_config() or {}).get("filters") or {}
    out = []
    targets = [t for t in cfg.get("target_keywords") or [] if str(t).strip()]
    if targets:
        if fts:
            terms = " OR ".join(f'"{str(t).replace(chr(34), "")}"' for t in targets)
            out.append(Job.id.in_(_fts_ids(f"role_title : ({terms})")))
        else:
            out.append(or_(*(Job.role_title.ilike(f"%{t}%") for t in targets)))
    for t in cfg.get("exclude_keywords") or []:
        if str(t).strip():
            out.append(or_(Job.role_title.is_(None), not_(Job.role_title.ilike(f"%{t}%"))))
    locs = [str(x) for x in cfg.get("locations") or [] if str(x).strip()]
    loc_clauses = [
        or_(Job.city.ilike(x), Job.location_raw.ilike(f"%{x}%"))
        for x in locs
        if x.lower() != "remote"
    ]
    if cfg.get("remote_ok") or any(x.lower() == "remote" for x in locs):
        loc_clauses.append(Job.workplace_type == "remote")
    if loc_clauses:
        out.append(or_(*loc_clauses))
    lo, hi = cfg.get("min_experience_years"), cfg.get("max_experience_years")
    # keep jobs whose stated range overlaps [lo, hi]; unstated experience is kept
    if hi is not None:
        out.append(or_(Job.experience_min_years.is_(None), Job.experience_min_years <= hi))
    if lo:
        out.append(or_(Job.experience_max_years.is_(None), Job.experience_max_years >= lo))
    return out


def build_job_query(session: Session, f: JobFilters) -> tuple[Select, object | None, str | None]:
    """-> (SELECT Job ... with filters applied, relevance column or None, FTS expression)."""
    fts = _fts_available(session)
    clauses = []
    rank = None
    match_expr = None
    stmt = select(Job)

    if f.q and f.q.strip():
        match_expr, excluded = parse_search(f.q)
        if fts:
            if match_expr:
                ranked = (
                    select(
                        literal_column("rowid").label("id"),
                        literal_column(f"bm25(jobs_fts, {FTS_WEIGHTS})").label("rank"),
                    )
                    .select_from(text("jobs_fts"))
                    .where(
                        text("jobs_fts MATCH :m").bindparams(
                            bindparam("m", match_expr, unique=True)
                        )
                    )
                    .subquery("ranked")
                )
                stmt = stmt.join(ranked, ranked.c.id == Job.id)
                rank = ranked.c.rank
            for term in excluded:
                clauses.append(Job.id.not_in(_fts_ids(f'"{term}"')))
        else:
            words = [w for w in re.findall(r'"([^"]+)"|(\S+)', f.q)]
            for phrase, word in words:
                term = phrase or word
                if term == "OR":
                    continue
                if term.startswith("-") and len(term) > 1:
                    clauses.append(not_(_like_any(term[1:])))
                else:
                    clauses.append(_like_any(term))

    if not f.include_closed:
        clauses.append(Job.is_active.is_(True))
    if f.company:
        clauses.append(Job.company_name.in_(f.company))
    if f.company_id:
        clauses.append(Job.company_id.in_(f.company_id))
    if f.platform:
        clauses.append(Job.source_platform.in_(f.platform))
    if f.country:
        named = [c for c in f.country if c.lower() != "unknown"]
        cc = [Job.country.in_(named)] if named else []
        if len(named) != len(f.country):
            cc.append(Job.country.is_(None))
        clauses.append(or_(*cc))
    if f.city:
        clauses.append(
            or_(*(or_(Job.city.ilike(c), Job.location_raw.ilike(f"%{c}%")) for c in f.city))
        )
    if f.workplace:
        clauses.append(Job.workplace_type.in_([w.lower() for w in f.workplace]))
    if f.employment_type:
        clauses.append(Job.employment_type.in_(f.employment_type))
    if f.posted_within_days is not None:
        since = date.today() - timedelta(days=f.posted_within_days)
        clauses.append(Job.posted_date >= since)
    if f.posted_after:
        clauses.append(Job.posted_date >= f.posted_after)
    if f.seen_after:
        clauses.append(Job.first_seen_at > f.seen_after.replace(tzinfo=None))
    if f.run_id is not None:
        clauses.append(Job.id.in_(select(NewJobEvent.job_pk).where(NewJobEvent.run_id == f.run_id)))
    if f.experience is not None:
        clauses.append(
            or_(
                and_(Job.experience_min_years.is_(None), Job.experience_max_years.is_(None)),
                and_(
                    or_(Job.experience_min_years.is_(None), Job.experience_min_years <= f.experience),
                    or_(Job.experience_max_years.is_(None), Job.experience_max_years >= f.experience),
                ),
            )
        )  # fmt: skip
    if f.has_salary is True:
        clauses.append(Job.salary_raw.is_not(None))
    elif f.has_salary is False:
        clauses.append(Job.salary_raw.is_(None))
    for w in f.exclude:
        if w.strip():
            clauses.append(or_(Job.role_title.is_(None), not_(Job.role_title.ilike(f"%{w}%"))))
    if f.profile:
        clauses += _profile_clauses(fts)
    if f.q and f.q.strip() and fts and match_expr is None and not parse_search(f.q)[1]:
        clauses.append(false())  # query had no searchable terms at all

    if clauses:
        stmt = stmt.where(and_(*clauses))
    return stmt, rank, match_expr


def apply_sort(stmt: Select, f: JobFilters, rank) -> Select:
    key = f.sort or ("relevance" if rank is not None else "posted")
    desc = f.order == "desc"
    if key == "relevance" and rank is not None:
        return stmt.order_by(rank.asc(), Job.id.desc())  # bm25: lower = better
    if key == "posted":
        # sort_date is never empty (posted date, else first-seen day) and indexed with
        # (is_active, sort_date, id), so this reads one page instead of sorting every job
        return stmt.order_by(Job.sort_date.desc() if desc else Job.sort_date.asc(), Job.id.desc())
    col = {
        "first_seen": Job.first_seen_at,
        "company": Job.company_name,
        "title": Job.role_title,
        "closing": Job.closing_date,
    }.get(key, Job.posted_date)
    # unknown values always sort last, whichever direction
    return stmt.order_by(col.is_(None), col.desc() if desc else col.asc(), Job.id.desc())


def count(session: Session, stmt: Select) -> int:
    """COUNT(*) with the same joins and filters, without selecting the job columns."""
    q = stmt.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    return session.scalar(q) or 0


def snippets(session: Session, ids: list[int], match_expr: str | None) -> dict[int, str]:
    """Description excerpt around the matched words, marked with ⟦ ⟧ (plain text, not HTML)."""
    if not ids or not match_expr or not _fts_available(session):
        return {}
    rows = session.execute(
        text(
            "SELECT rowid, snippet(jobs_fts, 4, :a, :b, ' … ', 24) FROM jobs_fts "
            "WHERE jobs_fts MATCH :m AND rowid IN (" + ",".join(str(int(i)) for i in ids) + ")"
        ),
        {"a": HIT_START, "b": HIT_END, "m": match_expr},
    )
    return {r[0]: r[1] for r in rows if r[1] and HIT_START in r[1]}
