"""Numbers worked out in Python from the extracted dates (never asked of the LLM).

Dates are counted in whole months. A missing start month counts as January, a missing end
month as December, and an end in the future (or a current role) is cut at today. Overlapping
jobs are merged, so two jobs held at once don't double the years.
"""

from datetime import date

from pydantic import BaseModel

from jobhunt.resume.schema import Experience, PartialDate, ResumeFacts

_GRAD_LEVELS = ("doctorate", "master", "bachelor", "associate", "diploma")


class ResumeComputed(BaseModel):
    years_experience: float | None  # full-time-ish roles: everything except internships
    years_experience_incl_internships: float | None
    first_job_start: str | None  # "YYYY-MM"
    highest_degree: str | None
    graduation_year: int | None  # end year of the highest degree
    years_since_graduation: int | None
    skill_years: dict[str, float]  # canonical skill -> years in roles that used it
    skill_last_used: dict[str, str]  # canonical skill -> "current" or "YYYY-MM"


def _month(d: PartialDate | None, *, end: bool) -> int | None:
    if not d or not d.year:
        return None
    return d.year * 12 + ((d.month or (12 if end else 1)) - 1)


def _span(exp: Experience, today_m: int) -> tuple[int, int] | None:
    start = _month(exp.start, end=False)
    if start is None:
        return None
    end = today_m if exp.is_current or exp.end is None else _month(exp.end, end=True)
    if end is None:
        return None
    end = min(end, today_m)
    return (start, end + 1) if end >= start else None  # +1: a Jan–Jan role is one month


def _merged_years(spans: list[tuple[int, int]]) -> float | None:
    if not spans:
        return None
    total, cur_s, cur_e = 0, None, None
    for s, e in sorted(spans):
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += cur_e - cur_s
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    total += cur_e - cur_s
    return round(total / 12, 1)


def _fmt(m: int) -> str:
    return f"{m // 12:04d}-{m % 12 + 1:02d}"


def compute(facts: ResumeFacts, today: date | None = None) -> ResumeComputed:
    today = today or date.today()
    today_m = today.year * 12 + today.month - 1

    spans = [(exp, _span(exp, today_m)) for exp in facts.experience]
    spans = [(exp, sp) for exp, sp in spans if sp]
    work = [sp for exp, sp in spans if exp.employment_type != "internship"]

    # map every spelling the resume uses to its canonical skill name
    canon = {}
    for s in facts.skills:
        canon[s.name.lower()] = s.canonical_name
        canon[s.canonical_name.lower()] = s.canonical_name
    by_skill: dict[str, list[tuple[int, int]]] = {}
    last_used: dict[str, int] = {}
    current: set[str] = set()
    for exp, sp in spans:
        for raw in exp.skills_used:
            name = canon.get(raw.lower(), raw)
            by_skill.setdefault(name, []).append(sp)
            last_used[name] = max(last_used.get(name, 0), sp[1] - 1)
            if exp.is_current:
                current.add(name)

    degrees = [
        e for e in facts.education if e.degree_level in _GRAD_LEVELS and e.end and e.end.year
    ]
    highest = min(degrees, key=lambda e: _GRAD_LEVELS.index(e.degree_level), default=None)
    grad_year = highest.end.year if highest else None

    return ResumeComputed(
        years_experience=_merged_years(work),
        years_experience_incl_internships=_merged_years([sp for _, sp in spans]),
        first_job_start=_fmt(min(sp[0] for sp in work)) if work else None,
        highest_degree=highest.degree_level if highest else None,
        graduation_year=grad_year,
        years_since_graduation=(today.year - grad_year) if grad_year else None,
        skill_years={k: _merged_years(v) or 0.0 for k, v in sorted(by_skill.items())},
        skill_last_used={
            k: "current" if k in current else _fmt(m) for k, m in sorted(last_used.items())
        },
    )
