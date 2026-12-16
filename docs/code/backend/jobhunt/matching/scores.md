# `backend/jobhunt/matching/scores.py`

**Source:** [scores.py](../../../../../backend/jobhunt/matching/scores.py)
**In one sentence:** The pure scoring functions, copied from the scoring notebook: which titles the resume is matched as, the title, requirements, recency and experience scores, the tier, and the weighted score.

## What it does

Every function takes plain values (dicts, lists, numpy arrays) and the part of the checked config it needs, and returns a number or a small record. Nothing here reads the database or files, so each rule can be tested on its own. All scores are between 0 and 1. Rounding to 3 decimals happens in [run.py](run.md), except in `title_scores`, whose score the shortlist compares.

A job's four scores and how they combine:

| Score | Formula (all numbers from `scoring.yaml`) |
|---|---|
| title | best over resume titles of `weight × (overlap_weight × word overlap + (1 − overlap_weight) × rescaled cosine)` |
| requirements | `keyword_weight × keyword score + (1 − keyword_weight) × embedding score`, or whichever one exists, or 0 |
| recency | 1.0 up to `full_days`, a straight line to 0.5 at `half_at_days`, then `old_score` |
| experience | band score blended toward `neutral_score` by how much the band's source is trusted |
| tier | A if all of title, requirements, experience meet tier A's bars; else B if they meet B's; else C |
| final `score` | `weights.title × title + weights.requirements × requirements + weights.experience × experience + weights.recency × recency` (sorts jobs inside a tier) |

The same flow as a diagram with the current numbers, and one job worked through: [How a job is scored](../../../../scoring-flow.md).

## Where it fits

- **Called by:** [run.py](run.md).
- **Depends on:** [config.py](config.md) section types, [text.py](text.md) (`normalize_title`, `SkillMatcher`), numpy.
- **DB tables / files:** none.

## Functions and classes

### `class ResumeTitle` (frozen dataclass)
- `title` (as written on the resume, or by the model for target roles), `core` (normalised), `weight`, `source` (`target role (core|adjacent|stretch)`, `most recent job`, `older job`).

### `resume_titles(parsed, cfg: TitleConfig) -> list[ResumeTitle]`
- **What it does:** the titles the resume is matched as.
  - Each of the model's `inferred.target_roles` whose `fit` is `core`, `adjacent` or `stretch`, weighted by `fit_weights`.
  - Each job title in `facts.experience`, internships left out: the first entry (the most recent) gets `past_title_weights.most_recent`, the rest `older`.
- Sorted by weight (highest first, stable), normalised with `normalize_title`, and de-duplicated by core: the first (highest-weight) entry of each core is kept. Entries with an empty core are dropped.
- An empty list makes the run fail with `resume has no titles to match`.

### `overlap(job_core, resume_core) -> float`
- The share of the resume title's words that appear in the job title (0 when the resume core has no words).

### `rescale(x, low, high)`
- Maps `[low, high]` linearly to `[0, 1]`, clipped at both ends. Works on a float (returns a float) or a numpy array (returns an array).

### `class TitleScore` (frozen dataclass)
- `score` (rounded to 3), `overlap` and `embedding` (the two parts for the best resume title; `embedding` is the rescaled cosine), `resume_title` (the best resume title as written; stored as `matched_resume_title`).

### `title_scores(job_cores, job_vecs, titles, resume_vecs, cfg) -> {core: TitleScore}`
- **What it does:** for every job core against every resume title at once: cosines by one matrix product (the vectors are unit length), rescaled with `title.rescale`; word overlaps; the weighted blend; the best resume title per job core wins.
- **Returns:** `{}` when there are no job cores or no resume titles.

### `candidate_skill_weights(resume_skills, matcher, cfg) -> {skill: weight}`
- **What it does:** how strongly the resume shows each skill. A resume skill counts as every dictionary skill its `name` or `canonical_name` mentions (found with the `SkillMatcher`), plus its canonical name (else name) itself. Its weight is `evidence_weights[evidence]` (`used_in_experience`, `used_in_project`, `listed_only`; missing or unknown evidence counts as `listed_only`). When several resume skills give the same skill, the strongest evidence wins.

### `keyword_score(job_skills, weights, min_count) -> float | None`
- **What it does:** the sum of the resume's weights for the skills found in the job's requirements text (0 for each the resume lacks), divided by `max(number of skills found, min_count)`.
- **Returns:** `None` only when the job's requirements text names no dictionary skill at all. With one or two skills found the score is still computed; dividing by `min_skill_count` (3) keeps one matched skill from scoring 1.

### `requirement_score(keyword, embedding, cfg) -> float`
- `keyword_weight × keyword + (1 − keyword_weight) × embedding` when both exist; the one that exists when only one does; 0 when neither does.

### `recency_score(age_days, cfg) -> float`
- 1.0 up to `full_days` (negative ages count as 0); then a straight line down to 0.5 at `half_at_days`; after that `old_score`. A job with no date gets `old_score`.

### `candidate_years(computed, inferred, cfg) -> float`
- The resume's years of experience, in this order: `computed.years_experience` (worked out in Python from the resume's dates, internships excluded); else `seniority_years[inferred.seniority]` (the model's seniority estimate); else `unknown_seniority_years`. There is no fallback to the years including internships.

### `band_score(years, lo, hi, cfg) -> float`
- 1.0 inside `[lo, hi]`. Under it: minus `under_penalty_per_year` per missing year, not below 0. Over it: minus `over_penalty_per_year` per extra year, not below `over_floor`. A missing `lo` is `missing_min_years`; a missing `hi` is `lo + missing_max_adds`.

### `experience_score(years, band, source, cfg) -> float`
- `confidence[source] × band_score + (1 − confidence[source]) × neutral_score`. `neutral_score` when the source is `unknown` or there is no band. Sources: `stated`, `description`, `title_level`, `similar_titles`, `unknown` (see [run.py](run.md) step 6).

### `tier(title, req, exp, cfg) -> "A" | "B" | "C"`
- The first of A, B whose three bars (`title`, `requirements`, `experience`) are all met; else C. Recency does not affect the tier.

### `weighted(scores, cfg) -> float`
- The weighted sum of the four scores, keyed `title`, `requirements`, `experience`, `recency`.
