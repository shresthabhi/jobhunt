"""One match run, start to finish, in the child process (`python -m jobhunt.matching`).

`execute(run_id)` scores every active job against one resume with the config stored for the
run, writes `match_results` and the new `match_first_seen` rows, and sets the run's counts.
Each step sets `match_runs.stage` and commits, so the page can show progress. Step numbers
follow the design (docs/designs/job-matching.md, file 8).
"""

from __future__ import annotations

import hashlib
import logging
import statistics
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from jobhunt.adapters.runner import paused
from jobhunt.db import SessionLocal
from jobhunt.matching import scores, text, vectors
from jobhunt.matching.config import ScoringConfig, config_from_body
from jobhunt.models import Job, MatchConfig, MatchFirstSeen, MatchResult, MatchRun, ResumeProfile
from jobhunt.util import utcnow

log = logging.getLogger(__name__)

DESCRIPTION_CHUNK = 500  # job ids per query when loading descriptions
SIMILAR_CHUNK = 500  # shortlisted cores per matrix product in the similar-titles lookup


class Skipped(Exception):
    """The run was not `queued` when the child started: left as it is."""


@dataclass
class _Job:
    id: int
    sort_date: date | None
    stated: tuple[float | None, float | None] | None
    core: str
    level: str | None
    title: scores.TitleScore | None = None
    # filled for the shortlist only
    row: dict[str, Any] = field(default_factory=dict)


def _r3(x: float | None) -> float | None:
    return None if x is None else round(float(x), 3)


def _median(values: Sequence[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return float(statistics.median(vals)) if vals else None


def _set_stage(session: Session, run: MatchRun, stage: str) -> None:
    run.stage = stage[:128]
    session.commit()
    log.info("run %s: %s", run.id, stage)


def _progress(session: Session, run: MatchRun, label: str):
    def report(done: int, total: int) -> None:
        _set_stage(session, run, f"{label} {done}/{total}")

    return report


def execute(run_id: int) -> str:
    """Run it. Returns the final status ('ok'); raises Skipped when the run was not queued.
    Any error or stop marks the run failed and is re-raised."""
    with SessionLocal() as session:
        run = session.get(MatchRun, run_id)
        if run is None:
            raise Skipped(f"match run {run_id} not found")
        # step 0: claim
        if run.status != "queued":
            raise Skipped(f"match run {run_id} is {run.status}, not queued")
        run.status, run.started_at, run.stage = "running", utcnow(), "starting"
        session.commit()
        try:
            _execute(session, run)
        except BaseException as e:
            session.rollback()
            if isinstance(e, SystemExit):
                error = "stopped (SIGTERM)"
            elif isinstance(e, KeyboardInterrupt):
                error = "stopped (Ctrl-C)"
            else:
                error = str(e) or type(e).__name__
                log.exception("run %s failed", run_id)
            run = session.get(MatchRun, run_id)
            run.status, run.error, run.finished_at, run.stage = "failed", error, utcnow(), None
            session.commit()
            raise
        return run.status


def _execute(session: Session, run: MatchRun) -> None:
    # --- step 1: resume and config ----------------------------------------------------------
    _set_stage(session, run, "loading resume")
    resume = session.get(ResumeProfile, run.resume_id)
    if resume is None or not resume.parsed:
        raise RuntimeError("resume is not extracted")
    cfg: ScoringConfig = config_from_body(session.get(MatchConfig, run.config_hash).body)
    parsed: dict[str, Any] = resume.parsed
    facts = parsed.get("facts") or {}
    resume_titles = scores.resume_titles(parsed, cfg.title)
    if not resume_titles:
        raise RuntimeError("resume has no titles to match")
    experience = facts.get("experience") or []
    resume_skills = facts.get("skills") or []
    matcher = text.SkillMatcher(
        cfg.requirements, [(s.get("name"), s.get("canonical_name")) for s in resume_skills]
    )
    skill_weights = scores.candidate_skill_weights(resume_skills, matcher, cfg.requirements)
    years = scores.candidate_years(resume.computed, parsed.get("inferred"), cfg.experience)
    max_chars = cfg.embedding.requirements_max_chars

    embedder = vectors.make_embedder(cfg)
    store = vectors.make_store(cfg, embedder)

    # --- step 2: title scores ---------------------------------------------------------------
    _set_stage(session, run, "loading jobs")
    rows = session.execute(
        select(
            Job.id,
            Job.role_title,
            Job.sort_date,
            Job.experience_min_years,
            Job.experience_max_years,
        ).where(Job.is_active.is_(True), Job.company_name.not_in(paused()))
    ).all()
    run.active_jobs = len(rows)
    jobs: list[_Job] = []
    for job_id, title, sort_date, lo, hi in rows:
        if not isinstance(title, str) or not title.strip():
            continue
        core, level = text.normalize_title(title, cfg.title)
        if not core:
            continue
        stated = (lo, hi) if lo is not None or hi is not None else None
        jobs.append(_Job(job_id, sort_date, stated, core, level))
    session.commit()

    cores = sorted({j.core for j in jobs})
    core_vecs = store.get_or_embed(
        "title",
        {c: c for c in cores},
        embedder,
        _progress(session, run, "embedding titles"),
    )
    _set_stage(session, run, "scoring titles")
    resume_vecs = embedder.embed([t.core for t in resume_titles])
    by_core = scores.title_scores(cores, core_vecs, resume_titles, resume_vecs, cfg.title)
    for j in jobs:
        j.title = by_core[j.core]

    # --- step 3: shortlist ------------------------------------------------------------------
    _set_stage(session, run, "shortlisting")
    short = [j for j in jobs if j.title.score >= cfg.shortlist.min_title_score]
    run.shortlisted = len(short)
    session.commit()

    # --- step 4: requirements ---------------------------------------------------------------
    _set_stage(session, run, "loading descriptions")
    descriptions: dict[int, str | None] = {}
    ids = [j.id for j in short]
    for start in range(0, len(ids), DESCRIPTION_CHUNK):
        chunk = ids[start : start + DESCRIPTION_CHUNK]
        descriptions.update(
            session.execute(select(Job.id, Job.description_text).where(Job.id.in_(chunk))).all()
        )
    session.commit()

    req_key: dict[int, str] = {}  # job id -> key of its embedded requirements text
    req_items: dict[str, str] = {}
    for j in short:
        req = text.requirements_text(descriptions.get(j.id), cfg)
        found = matcher.find(req)
        j.row["skills_matched"] = sorted(s for s in found if s in skill_weights)
        j.row["skills_missing"] = sorted(s for s in found if s not in skill_weights)
        j.row["req_keyword"] = scores.keyword_score(
            found, skill_weights, cfg.requirements.min_skill_count
        )
        cut = req[:max_chars]
        if cut.strip() and experience:
            key = hashlib.sha256(cut.encode("utf-8")).hexdigest()
            req_key[j.id] = key
            req_items[key] = cut

    req_vec_by_key: dict[str, np.ndarray] = {}
    if req_items:
        keys = list(req_items)
        vecs = store.get_or_embed(
            "requirements", req_items, embedder, _progress(session, run, "embedding requirements")
        )
        req_vec_by_key = dict(zip(keys, vecs, strict=True))
    else:
        _set_stage(session, run, "embedding requirements 0/0")

    _set_stage(session, run, "scoring requirements")
    exp_vecs = None
    if experience:
        exp_texts = [
            f"{e.get('title') or ''}. {e.get('description') or ''} "
            f"{' '.join(e.get('bullets') or [])}"[: cfg.embedding.experience_max_chars]
            for e in experience
        ]
        exp_vecs = embedder.embed(exp_texts)
    rescale = cfg.requirements.rescale
    for j in short:
        emb = None
        if exp_vecs is not None and j.id in req_key:
            cos = float((exp_vecs @ req_vec_by_key[req_key[j.id]]).max())
            emb = scores.rescale(cos, rescale.low, rescale.high)
        j.row["req_embedding"] = emb
        if (descriptions.get(j.id) or "").strip():
            j.row["req_score"] = scores.requirement_score(
                j.row["req_keyword"], emb, cfg.requirements
            )
        else:  # unknown is not a mismatch
            j.row["req_score"] = cfg.requirements.no_description_score

    # --- step 5: recency --------------------------------------------------------------------
    _set_stage(session, run, "scoring recency")
    for j in short:
        age = None if j.sort_date is None else max(0, (run.match_day - j.sort_date).days)
        j.row["age_days"] = age
        j.row["recency_score"] = scores.recency_score(age, cfg.recency)

    # --- step 6: experience -----------------------------------------------------------------
    _set_stage(session, run, "experience")
    ecfg = cfg.experience
    level_years = ecfg.level_years
    pool_lo: dict[str, list[float | None]] = defaultdict(list)
    pool_hi: dict[str, list[float | None]] = defaultdict(list)
    for j in jobs:  # every active job: stated or title-level years only
        band = j.stated or (level_years.get(j.level) if j.level else None)
        if band is not None:
            pool_lo[j.core].append(band[0])
            pool_hi[j.core].append(band[1])

    need_similar: set[str] = set()
    for j in short:
        if j.stated is not None:
            j.row["band"], j.row["exp_source"] = j.stated, "stated"
        elif found := text.years_from_description(descriptions.get(j.id), ecfg.description):
            j.row["band"], j.row["exp_source"] = found, "description"
        elif j.level and j.level in level_years:
            j.row["band"], j.row["exp_source"] = tuple(level_years[j.level]), "title_level"
        else:
            need_similar.add(j.core)

    similar = _similar_bands(
        sorted(need_similar), cores, core_vecs, pool_lo, pool_hi, ecfg.similar_titles
    )
    for j in short:
        if "exp_source" not in j.row:
            band = similar.get(j.core)
            j.row["band"] = band
            j.row["exp_source"] = "similar_titles" if band is not None else "unknown"
        j.row["exp_score"] = scores.experience_score(
            years, j.row["band"], j.row["exp_source"], ecfg
        )

    # --- step 7: tiers ----------------------------------------------------------------------
    _set_stage(session, run, "tiering")
    for j in short:
        r = j.row
        t, q, x, c = (_r3(j.title.score), _r3(r["req_score"]), _r3(r["exp_score"]),
                      _r3(r["recency_score"]))  # fmt: skip
        r["tier"] = scores.tier(t, q, x, cfg)
        r["score"] = _r3(
            scores.weighted({"title": t, "requirements": q, "experience": x, "recency": c}, cfg)
        )
        r["title_score"], r["req_score"], r["exp_score"], r["recency_score"] = t, q, x, c

    # --- step 8: new tags -------------------------------------------------------------------
    _set_stage(session, run, "new tags")
    first_seen: dict[int, date] = dict(
        session.execute(
            select(MatchFirstSeen.job_id, MatchFirstSeen.first_matched_on).where(
                MatchFirstSeen.resume_id == run.resume_id
            )
        ).all()
    )
    session.commit()
    for j in short:
        r = j.row
        if r["tier"] == "C":
            r["new_in_run"] = r["new_in_day"] = False
        elif j.id not in first_seen:
            r["new_in_run"] = r["new_in_day"] = True
        else:
            r["new_in_run"] = False
            r["new_in_day"] = first_seen[j.id] == run.match_day

    # --- step 9: write ----------------------------------------------------------------------
    _set_stage(session, run, "saving")
    finished = utcnow()
    results = []
    for j in short:
        r = j.row
        band = r["band"]
        results.append(
            {
                "run_id": run.id,
                "job_id": j.id,
                "tier": r["tier"],
                "score": r["score"],
                "title_score": r["title_score"],
                "title_overlap": _r3(j.title.overlap),
                "title_emb": _r3(j.title.embedding),
                "matched_resume_title": j.title.resume_title[:255],
                "req_score": r["req_score"],
                "req_keyword": _r3(r["req_keyword"]),
                "req_embedding": _r3(r["req_embedding"]),
                "skills_matched": r["skills_matched"],
                "skills_missing": r["skills_missing"],
                "exp_score": r["exp_score"],
                "exp_min": None if band is None else band[0],
                "exp_max": None if band is None else band[1],
                "exp_source": r["exp_source"],
                "recency_score": r["recency_score"],
                "age_days": r["age_days"],
                "new_in_run": r["new_in_run"],
                "new_in_day": r["new_in_day"],
            }
        )
    new_rows = [
        {
            "resume_id": run.resume_id,
            "job_id": x["job_id"],
            "first_matched_on": run.match_day,
            "first_matched_at": finished,
            "run_id": run.id,
            "score": x["score"],
            "tier": x["tier"],
        }
        for x in results
        if x["new_in_run"]
    ]
    if results:
        session.execute(insert(MatchResult), results)
    if new_rows:
        session.execute(insert(MatchFirstSeen), new_rows)
    tiers = [x["tier"] for x in results]
    run.tier_a, run.tier_b, run.tier_c = tiers.count("A"), tiers.count("B"), tiers.count("C")
    run.new_in_run = sum(x["new_in_run"] for x in results)
    run.new_in_day = sum(x["new_in_day"] for x in results)
    run.finished_at, run.status, run.stage = finished, "ok", None
    session.commit()
    log.info(
        "run %s ok: %s active, %s shortlisted, A %s / B %s / C %s, %s new",
        run.id, run.active_jobs, run.shortlisted, run.tier_a, run.tier_b, run.tier_c,
        run.new_in_run,
    )  # fmt: skip


def _similar_bands(
    need: list[str],
    cores: list[str],
    core_vecs: np.ndarray,
    pool_lo: dict[str, list[float | None]],
    pool_hi: dict[str, list[float | None]],
    cfg: Any,
) -> dict[str, tuple[float | None, float | None]]:
    """Band for each core in `need` from the median years of its closest pool titles.

    The pool is one row per core title: the median low and median high years of its jobs.
    For a core: the `neighbours` highest cosines, kept if >= `min_cosine`; the band is the
    median of their lows and of their highs. No neighbour left -> no entry (unknown). The
    vectors are the ones step 2 just read or embedded for every job core, so nothing is read
    from the store again."""
    if not need or not pool_lo:
        return {}
    index = {c: i for i, c in enumerate(cores)}
    pool = sorted(pool_lo)
    pool_med_lo = [_median(pool_lo[c]) for c in pool]
    pool_med_hi = [_median(pool_hi[c]) for c in pool]
    pool_vecs = core_vecs[[index[c] for c in pool]]
    k = min(cfg.neighbours, len(pool))
    out: dict[str, tuple[float | None, float | None]] = {}
    for start in range(0, len(need), SIMILAR_CHUNK):
        chunk = need[start : start + SIMILAR_CHUNK]
        sims = core_vecs[[index[c] for c in chunk]] @ pool_vecs.T
        top = np.argsort(-sims, axis=1, kind="stable")[:, :k]
        for row, core in enumerate(chunk):
            near = [i for i in top[row] if sims[row, i] >= cfg.min_cosine]
            if near:
                out[core] = (
                    _median([pool_med_lo[i] for i in near]),
                    _median([pool_med_hi[i] for i in near]),
                )
    return out
