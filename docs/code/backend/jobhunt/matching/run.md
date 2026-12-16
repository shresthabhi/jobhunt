# `backend/jobhunt/matching/run.py`

**Source:** [run.py](../../../../../backend/jobhunt/matching/run.py)
**In one sentence:** Runs one match run from start to finish in the child process: scores every active job against one resume with the config stored for the run, then writes `match_results`, the new `match_first_seen` rows and the run's counts.

## What it does

`execute(run_id)` is called by [\_\_main\_\_.py](__main__.md) in the child process that [launcher.py](launcher.md) started. It works through steps 0 to 9. Each step sets `match_runs.stage` to a short text and commits, so the run page (polling `GET /matches/{run_id}`) can show progress. The text rules come from [text.py](text.md), the formulas from [scores.py](scores.md), the vectors from [vectors.py](vectors.md).

Everything is held in memory until step 9, which writes all results in one transaction. A run that fails part-way therefore leaves no partial results.

### Step 0: claim the run (stage `starting`)
- Load the `match_runs` row. If it does not exist, or its status is not `queued` (for example recovery already marked it `failed`), raise `Skipped` and change nothing.
- Otherwise set `status = running`, `started_at = now`, commit.

### Step 1: resume and config (stage `loading resume`)
- Load the `resume_profiles` row. No row or no `parsed` data: fail with `resume is not extracted`.
- Read the config from `match_configs.body` for the run's `config_hash` and check it again with `config_from_body`. The run uses the config recorded when it was created, not `scoring.yaml` as it is now.
- Work out from the resume:
  - its titles (`scores.resume_titles`); none: fail with `resume has no titles to match`;
  - its experience entries (`facts.experience`) and skills (`facts.skills`);
  - a `SkillMatcher` built from the skill dictionary plus the resume's own skills;
  - each skill's evidence weight (`scores.candidate_skill_weights`);
  - its years of experience (`scores.candidate_years`: computed years, else the years for the model's seniority, else `unknown_seniority_years`).
- Create the embedder and the vector store (`vectors.make_embedder`, `vectors.make_store`).

### Step 2: title scores (stages `loading jobs`, `embedding titles n/N`, `scoring titles`)
- Load `id, role_title, sort_date, experience_min_years, experience_max_years` of every active job (no description). Store the count in `active_jobs`.
- Normalise each title to a core and a level word. Jobs with an empty title or an empty core are skipped (not scored, not stored).
- `store.get_or_embed("title", ...)` for every distinct core: stored cores are read, new ones embedded and stored, with progress in the stage text.
- Embed the resume's title cores directly (a handful; not stored) and score every distinct core with `scores.title_scores`. Each job gets its core's score.

### Step 3: shortlist (stage `shortlisting`)
- Keep jobs whose title score (already rounded to 3) is at least `shortlist.min_title_score`. Store the count in `shortlisted`. Only the shortlist goes through steps 4 to 9.

### Step 4: requirements (stages `loading descriptions`, `embedding requirements n/N`, `scoring requirements`)
- Load `description_text` for the shortlist only, 500 ids per query.
- For each job: the requirements text (`text.requirements_text`: the requirements section, else the first `fallback_chars` characters).
- Skills found in that text: `skills_matched` (the resume has them) and `skills_missing` (it does not), both sorted; `req_keyword` from `scores.keyword_score` (null only when no dictionary skill is found).
- The text cut to `embedding.requirements_max_chars` is embedded with key = SHA-256 of the cut text, but only when the cut text is not blank **and** the resume has experience entries. All those texts go through one `store.get_or_embed("requirements", ...)`; with none, the stage is set to `embedding requirements 0/0`.
- The resume's experience entries are embedded directly (not stored), each as `"<title>. <description> <bullets joined>"` cut to `requirements_max_chars`, internships included.
- `req_embedding` = the highest cosine between the job's requirements vector and any experience entry, rescaled with `requirements.rescale`; null when nothing was embedded for the job.
- `req_score` = `scores.requirement_score(req_keyword, req_embedding)`: the blend, either one alone, or 0.

### Step 5: recency (stage `scoring recency`)
- `age_days` = the run's `match_day` minus the job's `sort_date`, not below 0 (a date in the future counts as today). Using `match_day` instead of the clock keeps one "today" for the whole run even if it crosses midnight. No `sort_date`: `age_days` null and `recency_score = old_score`.

### Step 6: experience (stage `experience`)
- For each shortlisted job the band (`exp_min`, `exp_max`) comes from the first source that gives one, recorded in `exp_source`:
  1. `stated`: the job's `experience_min_years` / `experience_max_years` (either may be null);
  2. `description`: `text.years_from_description` on the whole description;
  3. `title_level`: `experience.level_years` for the title's level word;
  4. `similar_titles`: see below;
  5. otherwise `unknown` (no band; the score is `neutral_score`).
- `exp_score` = `scores.experience_score(years, band, source)`.
- **Similar titles.** A pool is built from **every active job**, not only the shortlist: each job's stated band, else its title-level band (descriptions are not read for jobs outside the shortlist). For each core title in the pool, the median low and median high of its jobs (missing values ignored). For each shortlisted core that still has no band: take the `similar_titles.neighbours` pool titles with the highest cosine, keep those with cosine `>= similar_titles.min_cosine`, and use the median of their lows and of their highs. No neighbour left: `unknown`.
- The lookup reuses the title vectors already in memory from step 2 (every active core was read or embedded there), so it does not read the vector store again. It is done with matrix products, 500 cores at a time.

### Step 7: tiers (stage `tiering`)
- Round the four scores to 3 decimals, then decide the tier (`scores.tier`) and the weighted `score` (`scores.weighted`, also rounded to 3). The stored scores are the ones the tier was decided on.

### Step 8: "new" tags (stage `new tags`)
- Read `{job_id: first_matched_on}` from `match_first_seen` for this resume.
- Tier A or B, not in it: `new_in_run = new_in_day = true`. In it with `first_matched_on` equal to this run's `match_day`: `new_in_run = false`, `new_in_day = true`. Otherwise both false. Tier C: both false.

### Step 9: write (stage `saving`)
- In one transaction: bulk-insert one `match_results` row per shortlisted job; insert one `match_first_seen` row (this run's `match_day`, `finished_at`, id, score, tier) for each row with `new_in_run`; set `tier_a`, `tier_b`, `tier_c`, `new_in_run`, `new_in_day`, `finished_at`, `status = ok`, `stage = null`; commit.
- Only one match runs at a time, so no other run can insert the same `match_first_seen` row between step 8 and this commit; the primary key `(resume_id, job_id)` would reject it anyway.

## Failure and stop handling

`execute` wraps steps 1 to 9 in a handler that catches `BaseException`, not only `Exception`, because a stop arrives as `SystemExit` (from the SIGTERM handler in [\_\_main\_\_.py](__main__.md)) or `KeyboardInterrupt` (Ctrl-C). The handler:

1. rolls back the open transaction (stage updates and counts committed earlier stay);
2. re-reads the run and sets `status = failed`, `finished_at = now`, `stage = null`, and `error`:
   - `stopped (SIGTERM)` for `SystemExit`,
   - `stopped (Ctrl-C)` for `KeyboardInterrupt`,
   - otherwise the exception text (or its class name when the text is empty), logged with a traceback;
3. commits and re-raises, so the process exit code is right (1, 143, or Ctrl-C's).

What survives a failure: the run row with its error; `active_jobs` and `shortlisted` if those steps were reached; vectors already stored in `data/embeddings.db` (each batch of 64 is stored as soon as it is embedded); the `match_configs` row. What does not: any `match_results` or `match_first_seen` rows (they are written only in step 9).

If the process dies without running Python code (`kill -9`, a hard crash, power loss), the row stays `running`; [launcher.py](launcher.md) later marks it `failed` with error `interrupted`.

## Where it fits

- **Called by:** [\_\_main\_\_.py](__main__.md) (`execute`, `Skipped`).
- **Depends on:** [text.py](text.md), [scores.py](scores.md), [vectors.py](vectors.md), [config.py](config.md) (`config_from_body`), [db.py](../db.md) (`SessionLocal`), [models.py](../models.md), [util.py](../util.md) (`utcnow`).
- **DB tables:** `match_runs` (read/write), `match_configs`, `resume_profiles`, `jobs` (read), `match_results`, `match_first_seen` (read; insert).
- **Files:** `data/embeddings.db` through the vector store; the fastembed model cache.

## Functions and classes

### Constants
- `DESCRIPTION_CHUNK = 500`: job ids per description query.
- `SIMILAR_CHUNK = 500`: shortlisted cores per matrix product in the similar-titles lookup.

### `class Skipped(Exception)`
- Raised by `execute` when the run does not exist or is not `queued`. The row is left as it is; [\_\_main\_\_.py](__main__.md) logs a warning and exits 0.

### `execute(run_id) -> str`
- **What it does:** steps 0 to 9 with the failure handling above, in its own session.
- **Returns:** the final status, `"ok"`.
- **Raises:** `Skipped`; or, after marking the run failed, whatever stopped it.

### `_execute(session, run)`
- Steps 1 to 9.

### `_similar_bands(need, cores, core_vecs, pool_lo, pool_hi, cfg) -> {core: (lo, hi)}`
- The similar-titles lookup of step 6. `need` are the cores without a band, `cores` / `core_vecs` the step-2 vectors of every active core, `pool_lo` / `pool_hi` each pool core's lows and highs. Cores with no neighbour above `min_cosine` get no entry.

### Helpers
- `_Job`: one active job in memory (id, `sort_date`, stated band, core, level, title score, and a `row` dict filled for the shortlist).
- `_r3(x)`: round to 3 decimals, keeping `None`.
- `_median(values)`: median ignoring `None`; `None` when nothing is left.
- `_set_stage(session, run, text)`: sets `stage` (cut to 128 characters), commits, logs it.
- `_progress(session, run, label)`: a progress callback for `get_or_embed` that sets the stage to `"<label> <done>/<total>"`.

## Gotchas and limits

- **Time.** Measured on a laptop CPU with 55,467 active jobs (about 2,300 shortlisted): about 3.5 minutes with an empty `data/embeddings.db` (26,425 distinct titles and about 1,500 requirement texts embedded), about 6 seconds once they are stored.
- The similar-titles pool has no `description` bands for jobs outside the shortlist (the notebook's pool did), because descriptions are loaded only for the shortlist.
- A resume with no experience entries gets no embedding part for requirements: `req_embedding` is null for every job and `req_score` is the keyword score (or 0).
- Jobs below the shortlist bar are not stored at all; only `active_jobs` and `shortlisted` record how many there were.
- `match_day` is set by the launcher when the run is created (local date), not when the child starts.
