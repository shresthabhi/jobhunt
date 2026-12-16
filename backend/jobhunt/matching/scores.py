"""Scoring functions copied from the notebook. Pure: no database, no files.

Each function takes the part of the config it needs. All scores are 0..1. Rounding to 3
decimals happens in the run (as the notebook does), not here, except `title_scores`, whose
score the shortlist compares.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from jobhunt.matching.config import (
    ExperienceConfig,
    RecencyConfig,
    RequirementsConfig,
    ScoringConfig,
    TitleConfig,
)
from jobhunt.matching.text import SkillMatcher, normalize_title

ExpSource = Literal["stated", "description", "title_level", "similar_titles", "unknown"]
Tier = Literal["A", "B", "C"]


# --- titles -------------------------------------------------------------------------------
@dataclass(frozen=True)
class ResumeTitle:
    title: str  # as written on the resume (or by the model, for target roles)
    core: str  # normalised
    weight: float
    source: str  # "target role (core)", "most recent job", "older job"


def resume_titles(parsed: Mapping[str, Any], cfg: TitleConfig) -> list[ResumeTitle]:
    """Titles the resume is matched as: target roles weighted by fit, then job titles
    (internships left out; the newest counts as `most_recent`). Deduplicated by core, keeping
    the highest weight; sorted by weight, highest first."""
    facts = parsed.get("facts") or {}
    inferred = parsed.get("inferred") or {}
    rows: list[tuple[str, float, str]] = []
    for r in inferred.get("target_roles") or []:
        fit = r.get("fit")
        if isinstance(r.get("title"), str) and fit in ("core", "adjacent", "stretch"):
            rows.append((r["title"], getattr(cfg.fit_weights, fit), f"target role ({fit})"))
    past = [
        e
        for e in facts.get("experience") or []
        if e.get("employment_type") != "internship" and isinstance(e.get("title"), str)
    ]
    for i, e in enumerate(past):
        if i == 0:
            rows.append((e["title"], cfg.past_title_weights.most_recent, "most recent job"))
        else:
            rows.append((e["title"], cfg.past_title_weights.older, "older job"))
    # stable sort by weight, then keep the first of each core (the notebook's drop_duplicates)
    rows.sort(key=lambda r: r[1], reverse=True)
    out: list[ResumeTitle] = []
    seen: set[str] = set()
    for title, weight, source in rows:
        core, _ = normalize_title(title, cfg)
        if not core or core in seen:
            continue
        seen.add(core)
        out.append(ResumeTitle(title, core, weight, source))
    return out


def overlap(job_core: str, resume_core: str) -> float:
    """Share of the resume title's words found in the job title."""
    job_words, resume_words = set(job_core.split()), set(resume_core.split())
    return len(job_words & resume_words) / len(resume_words) if resume_words else 0.0


def rescale(x: Any, low: float, high: float) -> Any:
    """Linear map of [low, high] to [0, 1], clipped. Works on floats and numpy arrays."""
    out = np.clip((np.asarray(x, dtype=np.float64) - low) / (high - low), 0.0, 1.0)
    return float(out) if np.ndim(out) == 0 else out


@dataclass(frozen=True)
class TitleScore:
    score: float  # rounded to 3
    overlap: float  # of the best resume title
    embedding: float  # rescaled cosine of the best resume title
    resume_title: str  # the best resume title, as written


def title_scores(
    job_cores: Sequence[str],
    job_vecs: np.ndarray,
    titles: Sequence[ResumeTitle],
    resume_vecs: np.ndarray,
    cfg: TitleConfig,
) -> dict[str, TitleScore]:
    """Per job core: weight * (overlap_weight * overlap + (1 - overlap_weight) * embedding),
    best resume title wins. Vectors are unit length, so the dot product is the cosine."""
    if not job_cores or not titles:
        return {}
    cos = np.asarray(job_vecs, dtype=np.float32) @ np.asarray(resume_vecs, dtype=np.float32).T
    emb = rescale(cos, cfg.rescale.low, cfg.rescale.high)
    ovl = np.array([[overlap(j, t.core) for t in titles] for j in job_cores])
    weights = np.array([t.weight for t in titles])
    pair = weights * (cfg.overlap_weight * ovl + (1 - cfg.overlap_weight) * emb)
    best = pair.argmax(axis=1)
    out: dict[str, TitleScore] = {}
    for i, core in enumerate(job_cores):
        b = int(best[i])
        out[core] = TitleScore(
            score=round(float(pair[i, b]), 3),
            overlap=float(ovl[i, b]),
            embedding=float(emb[i, b]),
            resume_title=titles[b].title,
        )
    return out


# --- requirements -------------------------------------------------------------------------
def candidate_skill_weights(
    resume_skills: Iterable[Mapping[str, Any]],
    matcher: SkillMatcher,
    cfg: RequirementsConfig,
) -> dict[str, float]:
    """{skill: evidence weight} for the resume. A resume skill counts as every dictionary
    skill its name or canonical name mentions, plus its canonical name; the strongest
    evidence wins."""
    ev = cfg.evidence_weights.model_dump()
    out: dict[str, float] = {}
    for s in resume_skills:
        weight = ev.get(s.get("evidence") or "listed_only", ev["listed_only"])
        canonical = s.get("canonical_name") or s.get("name")
        names = matcher.find(s.get("name")) | matcher.find(s.get("canonical_name"))
        if isinstance(canonical, str) and canonical.strip():
            names.add(canonical.strip())
        for skill in names:
            out[skill] = max(out.get(skill, 0.0), weight)
    return out


def keyword_score(
    job_skills: Iterable[str], weights: Mapping[str, float], min_count: int
) -> float | None:
    """Sum of the resume's weights for the job's skills / max(skills found, min_count).
    None when the job names no dictionary skill."""
    skills = set(job_skills)
    if not skills:
        return None
    return sum(weights.get(s, 0.0) for s in skills) / max(len(skills), min_count)


def requirement_score(
    keyword: float | None, embedding: float | None, cfg: RequirementsConfig
) -> float:
    """keyword_weight * keyword + (1 - keyword_weight) * embedding; either alone when the
    other is missing; 0 when both are."""
    if keyword is None and embedding is None:
        return 0.0
    if keyword is None:
        return float(embedding)  # type: ignore[arg-type]
    if embedding is None:
        return float(keyword)
    return cfg.keyword_weight * keyword + (1 - cfg.keyword_weight) * embedding


# --- recency ------------------------------------------------------------------------------
def recency_score(age_days: float | None, cfg: RecencyConfig) -> float:
    """1.0 up to full_days, a straight line to 0.5 at half_at_days, then old_score.
    No date counts as old."""
    if age_days is None:
        return cfg.old_score
    age = max(0.0, float(age_days))
    if age <= cfg.full_days:
        return 1.0
    if age <= cfg.half_at_days:
        return 1.0 - 0.5 * (age - cfg.full_days) / (cfg.half_at_days - cfg.full_days)
    return cfg.old_score


# --- experience ---------------------------------------------------------------------------
def candidate_years(
    computed: Mapping[str, Any] | None,
    inferred: Mapping[str, Any] | None,
    cfg: ExperienceConfig,
) -> float:
    """The resume's computed years, else the years for the model's seniority, else
    `unknown_seniority_years`."""
    years = (computed or {}).get("years_experience")
    if isinstance(years, (int, float)) and not isinstance(years, bool):
        return float(years)
    seniority = (inferred or {}).get("seniority")
    if seniority in cfg.seniority_years:
        return float(cfg.seniority_years[seniority])
    return float(cfg.unknown_seniority_years)


def band_score(years: float, lo: float | None, hi: float | None, cfg: ExperienceConfig) -> float:
    """1.0 inside [lo, hi]; under it lose under_penalty_per_year per year (not below 0); over
    it lose over_penalty_per_year per year (not below over_floor). A missing low end is
    `missing_min_years`; a missing top is low + `missing_max_adds`."""
    lo = cfg.missing_min_years if lo is None else lo
    hi = lo + cfg.missing_max_adds if hi is None else hi
    if years < lo:
        return max(0.0, 1.0 - cfg.under_penalty_per_year * (lo - years))
    if years > hi:
        return max(cfg.over_floor, 1.0 - cfg.over_penalty_per_year * (years - hi))
    return 1.0


def experience_score(
    years: float,
    band: tuple[float | None, float | None] | None,
    source: ExpSource,
    cfg: ExperienceConfig,
) -> float:
    """The band score pulled toward `neutral_score` by how much the band's source is
    trusted; `neutral_score` when the band is unknown."""
    if source == "unknown" or band is None:
        return cfg.neutral_score
    conf = getattr(cfg.confidence, source)
    raw = band_score(years, band[0], band[1], cfg)
    return conf * raw + (1 - conf) * cfg.neutral_score


# --- tier and final score -----------------------------------------------------------------
def tier(title: float, req: float, exp: float, cfg: ScoringConfig) -> Tier:
    """The first tier whose bars all three scores meet; else C."""
    for name in ("A", "B"):
        bars = getattr(cfg.tiers, name)
        if title >= bars.title and req >= bars.requirements and exp >= bars.experience:
            return name  # type: ignore[return-value]
    return "C"


def weighted(scores: Mapping[str, float], cfg: ScoringConfig) -> float:
    """Weighted sum of the four scores, keyed title / requirements / experience / recency."""
    w = cfg.weights
    return (
        w.title * scores["title"]
        + w.requirements * scores["requirements"]
        + w.experience * scores["experience"]
        + w.recency * scores["recency"]
    )
