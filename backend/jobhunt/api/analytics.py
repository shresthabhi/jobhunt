"""/analytics: job-market breakdowns computed fresh from the database on every request.

Scope: active jobs, optionally one country (default India) and a posted-date range. A date range
can only include jobs whose source published a posting date; jobs without one are counted and
reported as excluded, never placed by guess. Categories and levels come from jobhunt.classify.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobhunt.classify import OTHER, category, exp_from_text, level
from jobhunt.db import get_session
from jobhunt.models import Company, Job
from jobhunt.util import utcnow

router = APIRouter(tags=["analytics"])

LEVELS = ["Junior", "Mid", "Senior", "Unclear"]
AGE_BUCKETS = [
    ("0-7 days", 0, 7),
    ("8-30 days", 8, 30),
    ("31-90 days", 31, 90),
    ("91-180 days", 91, 180),
    ("181-365 days", 181, 365),
    ("Over a year", 366, None),
]
NOT_STATED = "Not stated"
# job id -> (content_hash, years stated in its description); re-read when the hash changes
_DESC_YEARS: dict[int, tuple[str | None, int | None]] = {}
TOP_COMPANIES = 25


class Named(BaseModel):
    name: str
    jobs: int


class CoverageRow(BaseModel):
    status: str
    companies: list[str]


class ConcentrationRow(BaseModel):
    company: str
    jobs: int
    cum_pct: float


class Breakdown(BaseModel):
    name: str
    total: int
    counts: dict[str, int]


class Analytics(BaseModel):
    generated_at: datetime
    data_as_of: datetime | None
    as_of_date: date
    country: str | None
    posted_from: date | None
    posted_to: date | None
    exclude_top: int
    excluded_companies: list[str]
    jobs: int
    companies_with_jobs: int
    jobs_dated: int
    undated_excluded: int
    coverage: list[CoverageRow]
    categories: list[Named]
    concentration: list[ConcentrationRow]
    concentration_rest: int
    levels: list[Named]
    level_basis: list[Named]
    level_by_category: list[Breakdown]
    age: list[Named]
    by_month: list[Named]
    age_by_category: list[Breakdown]
    undated_by_company: list[Named]


def _age_bucket(posted: date | None, today: date) -> str:
    if posted is None:
        return NOT_STATED
    days = max(0, (today - posted).days)
    for name, lo, hi in AGE_BUCKETS:
        if days >= lo and (hi is None or days <= hi):
            return name
    return NOT_STATED  # unreachable


def _named(counter: Counter, order: list[str] | None = None) -> list[Named]:
    keys = order if order else [k for k, _ in counter.most_common()]
    return [Named(name=k, jobs=counter[k]) for k in keys if counter[k] or order]


@router.get("/analytics", response_model=Analytics)
def analytics(
    country: str | None = Query("India", description="Country, or empty for all countries"),
    posted_from: date | None = Query(None, description="Posted on or after (inclusive)"),
    posted_to: date | None = Query(None, description="Posted on or before (inclusive)"),
    exclude_top: int = Query(0, ge=0, le=50, description="Leave out the N largest companies"),
    session: Session = Depends(get_session),
) -> Analytics:
    if posted_from and posted_to and posted_from > posted_to:
        raise HTTPException(422, "posted_from is after posted_to")
    today = date.today()
    country = (country or "").strip() or None

    q = select(
        Job.id, Job.company_name, Job.role_title, Job.department, Job.posted_date,
        Job.experience_min_years, Job.experience_max_years,
    ).where(Job.is_active.is_(True))  # fmt: skip
    if country:
        q = q.where(Job.country == country)
    rows = session.execute(q).all()

    dated_filter = posted_from is not None or posted_to is not None
    undated_excluded = 0
    if dated_filter:
        kept = []
        for r in rows:
            if r.posted_date is None:
                undated_excluded += 1
            elif (posted_from is None or r.posted_date >= posted_from) and (
                posted_to is None or r.posted_date <= posted_to
            ):
                kept.append(r)
        rows = kept

    per_company = Counter(r.company_name for r in rows)
    excluded = [c for c, _ in per_company.most_common(exclude_top)] if exclude_top else []
    if excluded:
        skip = set(excluded)
        rows = [r for r in rows if r.company_name not in skip]
        per_company = Counter(r.company_name for r in rows)

    # classify; the description is read only for jobs the title / experience field can't place
    cats: dict[int, str] = {}
    lvls: dict[int, tuple[str, str]] = {}
    need_desc: list[int] = []
    for r in rows:
        cats[r.id] = category(r.role_title, r.department)
        lv = level(r.role_title, r.experience_min_years, r.experience_max_years)
        lvls[r.id] = lv
        if lv[0] == "Unclear":
            need_desc.append(r.id)
    for i in range(0, len(need_desc), 900):
        chunk = need_desc[i : i + 900]
        hashes = dict(
            session.execute(select(Job.id, Job.content_hash).where(Job.id.in_(chunk))).all()
        )
        miss = [j for j in chunk if j not in _DESC_YEARS or _DESC_YEARS[j][0] != hashes.get(j)]
        if miss:
            for jid, desc in session.execute(
                select(Job.id, Job.description_text).where(Job.id.in_(miss))
            ):
                _DESC_YEARS[jid] = (hashes.get(jid), exp_from_text(desc))
        for jid in chunk:
            years = _DESC_YEARS.get(jid, (None, None))[1]
            if years is not None:
                lvls[jid] = ("Junior" if years < 2 else "Mid" if years < 6 else "Senior",
                             "description")  # fmt: skip

    cat_count = Counter(cats.values())
    cat_order = [c for c, _ in cat_count.most_common() if c != OTHER] + (
        [OTHER] if cat_count[OTHER] else []
    )
    lvl_count = Counter(v[0] for v in lvls.values())
    basis_count = Counter(v[1] for v in lvls.values())

    lvl_by_cat: dict[str, Counter] = defaultdict(Counter)
    age_by_cat: dict[str, Counter] = defaultdict(Counter)
    age_count: Counter = Counter()
    month_count: Counter = Counter()
    undated: Counter = Counter()
    for r in rows:
        c = cats[r.id]
        lvl_by_cat[c][lvls[r.id][0]] += 1
        b = _age_bucket(r.posted_date, today)
        age_count[b] += 1
        age_by_cat[c][b] += 1
        if r.posted_date:
            month_count[r.posted_date.strftime("%Y-%m")] += 1
        else:
            undated[r.company_name] += 1

    total = len(rows)
    conc, running = [], 0
    for name, n in per_company.most_common(TOP_COMPANIES):
        running += n
        conc.append(ConcentrationRow(company=name, jobs=n,
                                     cum_pct=round(100 * running / total, 1) if total else 0))  # fmt: skip

    by_status: dict[str, list[str]] = defaultdict(list)
    for name, status in session.execute(
        select(Company.name, Company.status).order_by(Company.name)
    ):
        by_status[status or "UNKNOWN"].append(name)
    coverage = sorted(
        (CoverageRow(status=s, companies=n) for s, n in by_status.items()),
        key=lambda c: -len(c.companies),
    )
    age_order = [b for b, _, _ in AGE_BUCKETS] + [NOT_STATED]

    return Analytics(
        generated_at=utcnow(),
        data_as_of=session.scalar(select(func.max(Company.last_run_at))),
        as_of_date=today,
        country=country,
        posted_from=posted_from,
        posted_to=posted_to,
        exclude_top=exclude_top,
        excluded_companies=excluded,
        jobs=total,
        companies_with_jobs=len(per_company),
        jobs_dated=sum(1 for r in rows if r.posted_date is not None),
        undated_excluded=undated_excluded,
        coverage=coverage,
        categories=[Named(name=c, jobs=cat_count[c]) for c in cat_order],
        concentration=conc,
        concentration_rest=total - running,
        levels=[Named(name=lv, jobs=lvl_count[lv]) for lv in LEVELS],
        level_basis=_named(basis_count),
        level_by_category=[
            Breakdown(name=c, total=cat_count[c], counts={lv: lvl_by_cat[c][lv] for lv in LEVELS})
            for c in cat_order
        ],
        age=[Named(name=b, jobs=age_count[b]) for b in age_order],
        by_month=[Named(name=m, jobs=month_count[m]) for m in sorted(month_count)],
        age_by_category=[
            Breakdown(name=c, total=cat_count[c], counts={b: age_by_cat[c][b] for b in age_order})
            for c in cat_order
        ],
        undated_by_company=_named(Counter(dict(undated.most_common(10)))),
    )
