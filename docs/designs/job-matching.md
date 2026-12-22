# Job matching: config-driven scoring in the app

*   **Author:** abhinav_github
*   **Status:** Implemented (2026-12-15). Later changes are not folded into this record; see
    [scoring-flow.md](../scoring-flow.md) and `scoring.yaml` for current behaviour and values.
*   **Date:** 2026-12-15

--------------------------------------------------------------------------------

## Overview

The notebook `backend/notebooks/job_scoring.ipynb` explored a way to score every active job
against one resume without any LLM call: four scores (title, requirements, recency, experience),
a tier (A, B, C) from minimum bars, and a weighted score to sort inside a tier. The approach is
accepted; this design builds it into the backend and the UI.

*   All tunable numbers go into one **scoring config file** that the user edits by hand.
*   Every scoring run **saves a copy of the config it used**, so it is always known which numbers
    produced a ranking, even after the file has changed.
*   Runs are grouped into **match days**. A day can hold several runs (new jobs arrived, the user
    re-ran it, the config changed). The latest finished run of a day is that day's result.
*   A job is **new** the first time it is ever matched for a resume. A per-resume record of
    first matches (`match_first_seen`) answers "what is new today" for any day, and each
    result row carries two tags: first matched in this run, and first matched on this day.
*   Scraping already runs on a schedule. Matching does not: the user starts it for one resume at a
    time from the UI. An automated pipeline that matches after each scrape is a later phase.
*   The part that turns text into vectors and finds similar vectors sits behind **one small
    interface**, so a vector database can replace today's numpy arrays later without changing the
    scoring code.
*   Jobs the job database marks as remote show a **Remote badge** in match results, on the Jobs
    page and on the job detail page.

## The Problem

1.  **The scoring is not reachable from the app.** To see matches for a resume, the user has to
    open Jupyter and run 68 cells. The Resumes page shows what was extracted but not which jobs fit.
2.  **Tuning means editing code.** Weights (`0.35 / 0.35 / 0.20 / 0.10`), tier bars, the
    `rescale` cut-offs, the shortlist threshold and the 89-skill dictionary are spread over code
    cells. Changing one requires knowing where it lives.
3.  **There is no record of which config produced a ranking.** Scores are not expected to repeat
    from one day to the next: the recency score changes as jobs age, and new jobs arrive with
    every scrape. What is missing is a record of the config behind each ranking, so a change in
    results can be traced to a config change rather than guessed at.
4.  **There is no view of what is new.** Jobs are scraped daily, but there is no way to see which
    matches appeared for the first time today, or in the last run, which is the question asked
    most often.
5.  **The vector work is welded to numpy and `.npz` files.** `embed_cached` writes one file per
    kind of text, rewrites the whole file on every addition, and keys rows by plain strings. It is
    the part most likely to be replaced (by sqlite-vec, LanceDB, Qdrant or similar). Today the
    notebook's scoring code calls it directly, so replacing it means rewriting the scoring.
6.  **Remote jobs are not visible.** 3,011 active jobs have `workplace_type = 'remote'`, set from
    the job board's own field or the location text, but neither the notebook output nor the Jobs
    pages show it.

## Goals

*   **G1. Score from the app.** On a resume's page, the user starts a match. The app shows the
    ranked jobs with tier, final score, the four scores, matched and missing skills, job age and
    the source of the experience band (the columns of the notebook's final table).
*   **G2. Same method as the notebook.** The backend uses the notebook's rules (title overlap and
    embedding, keyword coverage with the minimum of 3, recency bands, the asymmetric experience
    band with the four fallback sources, tier bars). No automated comparison against the notebook
    is required; the notebook was exploration and the backend becomes the reference.
*   **G3. One config file, edited by hand.** Every tunable number and list lives in one file. The
    backend checks it before a run starts; a config that fails the check (missing key, weights not
    adding up to 1, `low >= high`) stops the run with a message naming the bad key, and the run
    does not fall back to defaults. No tests for these checks yet: they are added once the
    scoring logic is settled.
*   **G4. Every run records its config.** Each run stores the full config it used, a hash of that
    config, the embedding model name, the resume's extraction version, why it started (`manual`,
    or `config_change` when its config hash differs from the latest earlier `ok` run of the same
    resume on the same day) and how many active jobs existed. Scores are stored per run and shown from
    storage; opening a run never recomputes it. All runs are kept.
*   **G5. Match days.** Every run belongs to a match day: the date it started, in the backend
    machine's local time. A day can have any number of runs. For each resume and day, the latest
    finished run is the day's result.
*   **G6. "New" means first matched, ever, for this resume.** A "matched job" is one in tier A
    or B of an `ok` run. A job is new on the day of the first `ok` run that matched it for the
    resume; after that it is never new again for that resume, even if it drops out and comes
    back. The first match is recorded once, in `match_first_seen` (resume, job, first matched
    date and time, the run that matched it, its score and tier), so "new on day D" is the jobs
    whose first match was on D, for any D.
    *   **Example** (runs D1 R1, D1 R2, D2 R1, D2 R2, D3 R1, D5 R1):
        *   D1 R1: the first run, every matched job is new.
        *   D1 R2: jobs not matched by D1 R1 are new. New on D1 = new in R1 + new in R2.
        *   D2 R1: jobs not matched by any run up to D1 are new.
        *   D2 R2: jobs matched in D2 R1 are not new in this run; jobs matched for the first
            time in R2 are. New on D2 = new in D2 R1 + new in D2 R2, including a job first
            matched in R1 that dropped out of R2.
        *   D3 R1: jobs matched by any run up to D2 are not new.
        *   D5 R1 (no run on D4): jobs matched by any run up to D3 are not new.
    *   Two tags are stored on each result row when the run finishes: **new in run** (this run
        is the job's first match) and **new in day** (the job's first match is on this run's
        match day, in this run or an earlier run that day). Tier C rows get neither.
    *   **Accepted trade-off (author decision):** the record is permanent and written in run
        order. A run with an experimental config that matches many jobs marks them all as seen
        for that resume, and later runs never show them as new. Deleting those rows does not
        restore the right dates, because later runs skipped them. Experiment on a separate
        resume row (upload the file again) to keep the real resume's record clean.
*   **G7. Vector work behind one interface.** Scoring code asks two questions only: "give me the
    vectors for these texts" and "find the texts most similar to this vector". Job requirements
    are embedded on demand, only for jobs that reach the shortlist. A vector is stored once per job
    text and reused by every later run and every resume; runs never copy vectors. Swapping
    the implementation is a config change plus one new class; no scoring module changes.
*   **G8. Remote badge everywhere a job is listed.** Any job whose `workplace_type` is `remote`
    shows a "Remote" badge in match results, on the Jobs page and on the job detail page. Match
    results can be filtered to remote only.

## Non-Goals

*   **No LLM call in matching.** Not for job requirement extraction, not for reranking. The resume
    itself is still extracted by Gemini on the Resumes page, as today.
*   **No repeatable scores across days.** Running the same config on two different days gives
    different scores (recency, new jobs). Only the config record is kept, not a way to replay an
    old run.
*   **No vector database now.** This design creates the seam (G7). Choosing and installing one is
    later work.
*   **No embedding of all jobs up front.** Requirements are embedded on demand (G7). A background
    job that embeds every job is later work, if on-demand turns out too slow.
*   **No editing the config from the UI.** The file is edited by hand. The UI only shows which
    config a run used.
*   **No automatic matching.** Matching starts only when the user clicks it, for the one resume
    on screen. Matching all resumes after each scrape is a later phase with its own design.
*   **No inferring remote from the description.** About 884 active jobs say "fully remote",
    "remote-first" or "work from anywhere" in the description but are not marked remote. They get
    no badge. Reading descriptions for this belongs in the scraper's parsing.
*   **No user accounts.** Resumes stay standalone; linking runs to a `user_id` comes after the auth
    branch.
*   **No automatic tuning.** Weights and bars are set by hand.
*   **No change to the notebook.** It stays as the place to experiment.

## Open Questions

*   None open. Resolved: matching runs for the resume selected in the UI only (automation is a
    later phase); all runs are kept and embeddings are never duplicated; with nothing earlier to
    compare with, every matched job is new.

## Critical User Journeys (CUJs)

### CUJ 1: Match a resume by hand

*   **Given**: A resume with status `ok` (extracted), and a valid scoring config file.
*   **When**: The user opens the resume's page and clicks "Find matching jobs".
*   **Then**: A run is created under today's match day with reason `manual` (or `config_change`,
    see CUJ 3). The page shows its
    progress. When it finishes, the page shows jobs grouped by tier A, B, C, sorted by score, each
    with its four scores, matched and missing skills, age, and a "Remote" badge where the jobs
    table says remote.

### CUJ 2: See what is new

*   **Given**: A resume with a finished run yesterday, and two finished runs today (R1 in the
    morning, R2 in the evening after more jobs were scraped).
*   **When**: The user opens R2 and chooses "New in run", then "New today".
*   **Then**: "New in run" lists R2's tier A and B jobs that no earlier run (R1 or any earlier
    day) had matched. "New today" lists every job first matched today, by R1 or R2, each with
    the run that first matched it, including jobs R1 found that R2 no longer has.

### CUJ 3: Change the config and run again the same day

*   **Given**: A finished run R1 today.
*   **When**: The user edits the config file (for example, requirements weight 0.35 → 0.45 and title
    0.35 → 0.25) and starts a new match.
*   **Then**: Run R2 is added to the same match day with reason `config_change`, because its config
    hash differs from R1's. R2 becomes today's result. R1 stays listed, and opening it shows R1's
    scores and R1's config.

### CUJ 4: Bad config

*   **Given**: The config file has weights that add up to 1.1.
*   **When**: The user starts a match.
*   **Then**: No run is created. The page shows the message, naming the key and the rule it broke.

### CUJ 5: Remote jobs

*   **Given**: Jobs with `workplace_type = 'remote'`.
*   **When**: The user views match results, the Jobs page, or a job's detail page.
*   **Then**: Those jobs show a "Remote" badge. In match results, "Remote only" hides the others.

## Technical Plan (Architecture)

### Pieces and how data flows

```text
 scoring.yaml (repo root, edited by hand)
        │ load + check (matching/config.py) ──► bad config: 400, no run created
        ▼
 POST /resumes/{id}/matches ──► match_runs row (status queued, match_day, reason, config_hash)
        │                       match_configs row (one per distinct config hash)
        ▼
 Child process: python -m jobhunt.matching --run <id>   (matching/launcher.py starts it)
 Match runner (matching/run.py)
   1. load resume (parsed + computed) and active jobs (one lean query, no HTML)
   2. title score    ─┐
   3. shortlist       │  text rules: matching/text.py      scores: matching/scores.py
   4. requirements   ─┤  vectors:  matching/vectors.py  ── Embedder + VectorStore interfaces
   5. recency         │                                     (sqlite-vec in data/embeddings.db)
   6. experience     ─┘
   7. tiers + weighted score
   8. "new" tags from match_first_seen; record this run's first matches
   9. write match_results rows, set run status ok (or failed + error)
        ▼
 GET  /resumes/{id}/matches          runs for a resume, grouped by match day
 GET  /matches/{run_id}              one run: meta, counts, the config it used
 GET  /matches/{run_id}/results      scored rows + job fields; filters tier/new/remote
        ▼
 UI: Resume page "Matches" section · RemoteBadge on Matches, Jobs, JobDetail
```

### The config file

*   A new file `scoring.yaml` at the repo root, next to `config.yaml`. It is separate because it
    changes often while tuning and every run records it; `config.yaml` holds scraping settings.
    Its path is a setting (`JOBHUNT_SCORING_CONFIG_FILE`), like `config_file` today.
*   It holds every number and list the notebook kept in code cells: the four weights, tier bars,
    `rescale` cut-offs for titles and requirements, the shortlist threshold, the keyword/embedding
    blend (0.7 / 0.3), the minimum skill count (3), title fit weights, evidence weights, recency
    bands, experience penalties, fallback confidences and level bands, the similar-title cut-off
    (0.85) and neighbour count (10), the requirements text limit (1,200 characters; since 2026-12-18, 2,800 for job text and a separate
    `experience_max_chars` of 1,200 for resume entries), the embedding
    model name, and the skill dictionary with aliases and the case-sensitive list.
*   The title normalisation word lists (abbreviations, level words, noise words) and the
    requirements heading patterns also live there, because tuning them changes results just as
    much as a weight does.
*   It is read with `yaml.safe_load` and checked by a pydantic model (`ScoringConfig`). Any
    problem raises `ConfigError`, whose message names the key path, for example
    `weights: must add up to 1, got 1.1`. The full list of checks is in file 4 of the
    implementation plan (exact key sets, scores in 0–1, weights adding up to 1, day, count and
    year limits, patterns that compile), plus problems with the file itself (missing, invalid
    YAML, empty).
*   **The record.** The checked config is turned into canonical JSON (sorted keys, no spaces) and
    hashed with SHA-256. Table `match_configs` stores each distinct config once: hash, the JSON,
    the raw file text (comments included, so the user's notes survive), and when it was first seen.
    Each run points at its hash. Editing the file and running again adds one new `match_configs`
    row; running again without edits adds none.
*   The file is read at the start of each run, not cached, so an edit takes effect on the next run
    without restarting the backend.

### Runs, days and results

*   **`match_runs`**: id, `resume_id`, `match_day` (date the run was created, backend machine's
    local time), `reason` (`manual` or `config_change`), `status` (`queued`, `running`, `ok`,
    `failed`), `stage` (short text shown as progress, for example `embedding requirements 600/2,242`),
    `error`, `config_hash`, `embedding_model`, `resume_schema_version`, `resume_extracted_at`, `pid`,
    `active_jobs`, `shortlisted`, `tier_a`, `tier_b`, `tier_c`, `new_in_run`, `new_in_day`,
    `created_at`, `started_at`, `finished_at`.
*   `reason` is `config_change` when an earlier `ok` run of this resume has the same `match_day` and the latest such run has a different `config_hash`; otherwise `manual` (including when there is no earlier `ok` run that day). Failed, queued and running runs are ignored. The value set is open so the
    later automated pipeline can add `after_scrape`.
### How a run executes (Decision 2, chosen by author: child process)

*   `POST /resumes/{id}/matches` checks the config, writes the `match_configs` and `match_runs`
    rows (status `queued`), starts `python -m jobhunt.matching --run <id>` with `subprocess.Popen`
    in its own session (`start_new_session=True`, as `api/launcher.py` does for scrapes), stores
    the process id in `match_runs.pid`, and returns 202 with the run. The page polls
    `GET /matches/{run_id}` every 2 seconds while the status is `queued` or `running`.
*   The child sets `running`, updates `stage` as it goes, and at the end writes all
    `match_results` rows and the counts in one transaction, then sets `ok`. On any error, or a
    stop request, it sets `failed` with the error text. A crash part-way leaves no partial results, because results
    are written only at the end. Vectors embedded before a crash are already in
    `embeddings.db`, so the next run does not embed them again.
*   The child loads the embedding model once per run (about 1–2 seconds).
*   **One match process at a time, for any resume.** Two runs together would compete for the CPU
    while embedding and slow both. Starting a match while any run is `queued` or `running`
    returns 409 whose `detail` is one plain sentence naming the running run's resume, run id and
    stage, the same style as the scrape 409.
*   **Recovery.** Runs that are `queued` or `running` but whose process is no longer alive are
    marked `failed` with error `interrupted`. This is checked in three places: once at backend
    start; every minute by the existing scheduler tick in `api/scheduler.py`, which already
    recovers scrapes, but only when the `auto_resume` setting is on (it is on by default; it
    controls whether interrupted scrapes are resumed on their own); and whenever the run page
    asks for a run's status. They are not restarted on their own: the user clicks again, and the stored
    vectors make the retry fast.
*   Writing to `jobhunt.db` while scrape processes also write is covered by the existing WAL mode
    and 60-second busy timeout.
*   **The day's result** is not stored. It is a query: the latest `ok` run of that resume and
    `match_day`.
*   **`match_results`**: one row per shortlisted job per run (about 2,000 rows), primary key
    `(run_id, job_id)`. Columns: `tier`, `score`, `title_score`, `title_overlap`, `title_emb`,
    `matched_resume_title`, `req_score`, `req_keyword`, `req_embedding`, `skills_matched` (JSON
    list), `skills_missing` (JSON list), `exp_score`, `exp_min`, `exp_max`, `exp_source`,
    `recency_score`, `age_days`, `new_in_run`, `new_in_day`. Index `(run_id, tier, score)`.
    Job fields (company, title, location, `workplace_type`) are joined from `jobs` when read, not
    copied. Jobs below the shortlist bar are not stored; their title score alone ruled them out.
*   **`match_first_seen`**: one row per resume and job, written the first time an `ok` run puts
    the job in tier A or B: `resume_id`, `job_id`, `first_matched_on` (that run's
    `match_day`), `first_matched_at` (that run's `finished_at`), `run_id`, `score`, `tier`.
    Rows are only ever inserted, never updated (Decision 3, chosen by author: stored table).
*   **"New" tags** are worked out at step 8: read the resume's `match_first_seen` job ids and
    dates; a tier A/B job not in it is new in this run (and new in day); a job in it whose
    `first_matched_on` equals this run's `match_day` is new in day only. The run's new first
    matches are inserted in the same transaction as its results, so a failed run records
    nothing. Tier C rows always get `false`.
*   **New on a day** is a query on `match_first_seen` (`resume_id`, `first_matched_on`), not a
    scan of every run's results.
*   **Disk:** about 2,000 rows × roughly 250 bytes ≈ 0.5 MB per run in `jobhunt.db`.

### The vector seam (`Embedder` and `VectorStore`)

Two interfaces in `matching/vectors.py`. Scoring code depends only on these:

```text
Embedder
  model_name: str
  dim: int
  embed(texts: list[str]) -> float32 array (n, dim), unit length

VectorStore
  get(kind: str, keys: list[str]) -> dict[key, vector]          # only the keys it has
  put(kind: str, items: dict[key, vector]) -> None
  get_or_embed(kind, items: dict[key, text], embedder) -> float32 array in key order
        # get, embed the missing ones, put them, return all; reports progress through a callback
  all(kind: str) -> (keys, float32 array)                        # every stored vector of a kind
  nearest(kind, vector, k, allowed_keys=None) -> list[(key, cosine)]
```

*   `kind` is `title` (key: the normalised core title) or `requirements` (key: the SHA-256 of the
    exact text that is embedded, after the requirements section is cut out and limited to
    `requirements_max_chars`). The key therefore changes whenever the embedded text changes:
    an edited posting, or a config edit to `heading_pattern`, `end_heading_pattern`,
    `fallback_chars` or `requirements_max_chars`. It never depends on `content_hash`, which can
    be empty. Two jobs with identical requirements text share one vector. The run keeps the
    job id → key mapping in memory; it is not stored.
*   **When vectors are deleted.** Because a key is the text itself (a core title, or a hash of the
    embedded text) and vectors are per model, a stored key never needs a different vector.
    `get_or_embed` embeds only keys that `get` did not return, so in normal use nothing is ever
    replaced or deleted. Deletion happens in three places only:
    1.  **Inside `put`, as a guard.** vec0 rejects a second insert of the same key
        (`INSERT OR REPLACE` and `INSERT OR IGNORE` both fail with `UNIQUE constraint failed`;
        checked). `put` runs `DELETE ... WHERE key IN (...)` for its batch, then `INSERT`, in
        one transaction. This only matters if the same key is embedded twice, for example by a
        notebook and the backend at the same time; it keeps that case from crashing a run.
    2.  **Never for old postings in this phase.** Vectors of closed or edited jobs stay in
        `embeddings.db`. They are about 1.5 KB each, so even every job ever seen is under
        100 MB. A cleanup command that drops requirement keys no active job maps to is later
        work, if the file grows.
    3.  **By hand, all at once.** `embeddings.db` can be deleted at any time; the next run
        embeds again.
    Vectors are also scoped by model name, so changing `embedding_model` in the config never mixes
    vectors from two models; it just embeds again.
*   Similarity is computed by scoring code with numpy on the arrays these calls return. At today's
    sizes (26k titles, a 2k-job shortlist) that is three or four matrix products and takes under a
    second.
*   **Where a vector database plugs in later.** A new `VectorStore` class implements the same five
    calls. The title score still compares each resume title against every job title with numpy
    on `all("title")`; a store too large for that would switch the title step to `nearest` with
    a large `k`, which changes results only for jobs outside that top `k`. No other scoring code
    changes. This is the part of G7 that cannot be fully proven until a second store
    exists; the plan keeps the interface small so the second store has little to implement.
*   **Embedder:** `FastEmbedEmbedder` wraps `fastembed.TextEmbedding` with the model from the
    config (`BAAI/bge-small-en-v1.5`), cache folder `~/.cache/fastembed`. The model is loaded once
    per process and kept.
*   **Storage behind `VectorStore` today (Decision 1, chosen by author: sqlite-vec).**
    `SqliteVecStore` keeps vectors in a separate file, `data/embeddings.db` (gitignored, safe to
    delete: it is rebuilt by re-embedding). One `vec0` virtual table per kind and model, named
    from them (for example `vec_title_bge_small_en_v1_5`), with columns `key TEXT PRIMARY KEY` and
    `embedding float[384]` using cosine distance. Because sqlite-vec has nearest-neighbour search,
    `nearest(kind, vector, k, allowed_keys=None)` is part of `VectorStore` from the start. The
    experience fallback does not use it: it compares many titles against one fixed pool, which
    is one numpy matrix product over vectors read once (file 8, step 6).
*   **Loading the extension.** The backend's Python (pyenv 3.12.8) was built without
    `enable_load_extension`, so `import sqlite3` cannot load sqlite-vec: checked, it raises
    `AttributeError`. The store therefore opens `embeddings.db` with the `sqlean.py` package, a
    drop-in `sqlite3` module that bundles its own SQLite (3.55) with extension loading on. Checked
    on this machine: sqlite-vec 0.1.9 loads, inserting 26,000 vectors takes 0.2 s, a top-10 search
    over them 8 ms. The main database keeps using the standard `sqlite3` through SQLAlchemy; only
    the vector store uses `sqlean`. The Docker image (`python:3.12-slim`) would load the
    extension with plain `sqlite3`, but using `sqlean` everywhere keeps one code path.
*   New dependencies: `sqlite-vec` and `sqlean.py` (under 10 MB together).

### Remote badge

*   A small `RemoteBadge` component in the frontend shows "Remote" when `workplace_type` is
    `remote`. It replaces the plain text on the Jobs list row and the "Workplace" field on the job
    detail page, and appears on match result rows. The Jobs page already has a workplace filter;
    it is unchanged.
*   Match results gain a `remote=true` filter on `GET /matches/{run_id}/results` (join on
    `jobs.workplace_type = 'remote'`).
*   No scraper change and no new column: the field and its 3,011 remote jobs exist today.

### Dependencies and size

*   `fastembed` (with `onnxruntime`, `tokenizers`, `numpy`) moves from the `notebook` group to the
    backend's main dependencies: about 150 MB in `.venv` and in the Docker image. `pandas` and
    `jupyterlab` stay in the `notebook` group; the backend code uses numpy and plain Python only.
*   The 64 MB model downloads on the first run in each environment (including a fresh Docker
    container unless the cache folder is a volume).

### Time per run (from the notebook, laptop CPU)

*   Loading jobs, titles and scoring: about 10–20 seconds.
*   Embedding: only texts not stored before. The first run ever embeds ~26k titles (about 1 minute)
    and its shortlist's requirements (about 8 minutes for 2,200 jobs). Later runs embed only new
    titles and the requirements of newly shortlisted jobs, usually a few hundred: under a minute.

## Alternatives Considered

There was no separate brainstorm brief; these come from the matching discussion and the notebook
work in the same session.

### Alternative A: LLM matching or LLM reranking of the top jobs

*   **Pros**: Reads a job ad the way a recruiter does; handles cases rules miss (hardware
    "backend" roles, unusual titles). Reranking only the top 50 would cost about ₹2–3 per run.
*   **Cons**: A paid call on every run, results that change between calls, and every job sent to
    an outside service.
*   **Reason for Rejection**: Rejected by author: matching must not use an LLM.

### Alternative B: One weighted score, no tiers

*   **Pros**: Simplest to explain and to tune: four weights.
*   **Cons**: One high score hides a low one: a perfect title with a 10-year experience gap still
    lands near the top.
*   **Reason for Rejection**: Rejected by author in favour of tiers with minimum bars, and the
    weighted score only for sorting inside a tier.

### Alternative C: Whole-document similarity (TF-IDF or one embedding of resume vs job)

*   **Pros**: One number per job, little code.
*   **Cons**: Cannot say why a job matched (no matched or missing skills), mixes title, skills and
    seniority into one value that cannot be tuned separately, and long job ads exceed the
    512-token model limit.
*   **Reason for Rejection**: Rejected by author: four separate, explainable scores were chosen,
    with keywords and embeddings used side by side inside the title and requirements scores.

### Alternative D: Embed every job's requirements up front

*   **Pros**: Every run is fast from the first; the whole catalogue is ready for search.
*   **Cons**: About 3 hours of CPU once and a background job to keep it current, for jobs that may
    never reach any resume's shortlist.
*   **Reason for Rejection**: Rejected by author: embed on demand, only for shortlisted jobs, and
    keep the vectors for reuse.

### Alternative E: Compute scores when a run is viewed, instead of storing them

*   **Pros**: No result rows on disk; always shows the current config's view.
*   **Cons**: Scoring runs every time a page opens, and an old run can no longer be shown as it was,
    because recency and the job set have moved on.
*   **Reason for Rejection**: Rejected by author: scores are stored per run, and scoring runs only
    when asked.

### Alternative F: Put the scoring settings in `config.yaml`

*   **Pros**: One settings file for the whole project.
*   **Cons**: Scrape settings and scoring settings change at different rates, and every run would
    record scrape settings it does not use.
*   **Reason for Rejection**: Rejected by author: scoring gets its own file.

### Alternative G: Store vectors in `.npz` files or a plain SQLite table

*   **Pros**: `.npz` is what the notebook does, with no new dependency. A plain SQLite table adds
    vectors one at a time, is safe with concurrent writes, and needs no extension.
*   **Cons**: `.npz` rewrites the whole file on every addition and can lose vectors when two
    processes write at once. Neither has nearest-neighbour search, so the vector-database seam
    would have no second user of `nearest` until a real vector database arrives.
*   **Reason for Rejection**: Rejected by author in favour of sqlite-vec, accepting the `sqlean.py`
    driver needed because the backend's Python cannot load extensions.

### Alternative H: Run matching in a thread of the API process, or inside the request

*   **Pros**: A thread needs the least code and keeps the model loaded between runs. Running inside
    the request needs no background machinery at all.
*   **Cons**: A thread dies with every backend restart or code reload. Inside the request, the first
    run's ~9 minutes exceeds browser and proxy timeouts.
*   **Reason for Rejection**: Rejected by author in favour of a child process, as scrapes already do.

### Alternative I: Start matching automatically after each full scrape

*   **Pros**: Fresh matches every day without a click; daily "new" tags fill in on their own.
*   **Cons**: Needs a rule for which resumes to match and a queue, since one run at a time would
    block the rest.
*   **Reason for Rejection**: Rejected by author for this phase: matching is started by hand for the
    resume on screen. An automated pipeline is a later phase.

### Alternative J: Mark jobs remote from the description text too

*   **Pros**: About 884 more active jobs would get the badge ("fully remote", "remote-first").
*   **Cons**: Free text is ambiguous ("remote interviews", "occasional remote work"), so some badges
    would be wrong.
*   **Reason for Rejection**: Rejected by author: the badge uses only the jobs table's
    `workplace_type`.

### Alternative K: Require the backend to match the notebook exactly, by test

*   **Pros**: Proves the move from notebook to backend changed nothing.
*   **Cons**: Ties every later improvement to updating the notebook as well.
*   **Reason for Rejection**: Rejected by author: the notebook was exploration; the backend becomes
    the reference. Tests are added once the logic settles.

### Alternative L: PyTorch with `sentence-transformers` for embeddings

*   **Pros**: The most common way to run the model; more models are available.
*   **Cons**: About 1 GB of extra packages on a disk with 16 GB free, for the same
    `bge-small-en-v1.5` model.
*   **Reason for Rejection**: Rejected during the notebook work: `fastembed` runs the same model on
    `onnxruntime` for about 150 MB.

### Alternative M: "New" compared with the previous day's result only

*   **Pros**: A bad run is corrected by the next one; no extra table.
*   **Cons**: A job near the tier B bar that drops in and out shows as new again and again; a job
    matched on D1, missed on D2 and matched on D3 is "new" on D3.
*   **Reason for Rejection**: Rejected by author: new means first matched, ever, for the resume.

### Alternative N: Work out first matches with a query over `match_results`

*   **Pros**: Never out of step with the results; excluding a bad run fixes "new" at once; changing
    the rule later is a query change.
*   **Cons**: Needs every run's results kept forever (about 0.5 MB per run); deleting old results
    to save disk would make old jobs "new" again.
*   **Reason for Rejection**: Rejected by author in favour of a stored table (Decision 3),
    accepting that a bad run's first matches are permanent. A rebuildable stored table (with
    excluded runs and a rebuild command) was also rejected as the most code.

--------------------------------------------------------------------------------

## Non-Functional Requirements

*   **Privacy**: Resumes and their results stay in local files (`data/jobhunt.db`,
    `data/embeddings.db`, both gitignored). Embedding runs on the local CPU; no text leaves the
    machine during matching.
*   **Performance**: First run for a new resume about 9 minutes (embedding); later runs under a
    minute. Viewing a run reads stored rows only.
*   **Storage**: about 0.5 MB per run in `jobhunt.db`; `embeddings.db` grows about 1.5 KB per
    embedded text (about 40 MB for all titles, up to about 85 MB if every job's requirements are
    eventually embedded).
*   **Rollback**: The feature adds tables, a separate vector file and new routes. Rolling back is
    the migration's downgrade (drops the four tables) and deleting `data/embeddings.db`; scraping
    and the Jobs pages do not depend on any of it, except the badge, which only reads an existing
    field.

### Future Improvements

*   **Automated pipeline**: match chosen resumes after each full scrape, with a queue instead of
    the one-run-at-a-time rule.
*   **Tests**: unit tests for the scoring functions and the config checks once the logic settles.
*   **Labelled set**: mark 50 jobs per resume as fit / not fit and tune weights and bars against it.
*   **Bigger skill dictionary**, including hardware terms, so hardware "backend" roles score lower.
*   **Remote from description** in the scraper's parsing, if the badge's coverage turns out too low.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

"The notebook" means `backend/notebooks/job_scoring.ipynb`; the backend copies its logic, with
every constant read from `scoring.yaml` instead.

### Target Files to Create/Modify

#### 1. `scoring.yaml` (Create, repo root)

*   **Type / Scope**: Configuration, edited by hand.
*   **Proposed Changes**: Every number, word list and pattern the scoring uses, in one file
    (G3). Nothing tunable stays in code. The file opens with a comment block that explains the
    approach, and every section has a comment saying what its values mean and which way to move
    them. Top-level keys and what they hold:

    ```yaml
    # scoring.yaml: how jobs are scored against one resume. Edited by hand.
    #
    # Approach (no LLM):
    #   1. Title score: word overlap + embedding similarity between each resume title and the
    #      job title. Jobs below shortlist.min_title_score are dropped here.
    #   2. Requirements score: skills found in the job's requirements text (keywords), blended
    #      with embedding similarity to the resume's experience entries.
    #   3. Recency score: newer postings score higher.
    #   4. Experience score: the resume's years against the job's band (stated, or guessed from
    #      the description, the title's level word, or similar titles).
    #   A job gets the first tier (A, then B) whose minimum bars it meets, else C. Inside a tier,
    #   jobs are sorted by the weighted score.
    #
    # Every run stores a copy of this file. Editing it never changes old runs; the next run
    # uses the new values and is marked "config_change". All scores are 0..1.
    # Quote words YAML would read as true/false/null/numbers: "on", "no", "1".

    version: 1                       # bump when the shape of this file changes
    embedding:
      model: BAAI/bge-small-en-v1.5   # changing it re-embeds everything (vectors are per model)
      requirements_max_chars: 1200   # since 2026-12-18: 2800, plus experience_max_chars: 1200
    weights: {title: 0.35, requirements: 0.35, experience: 0.20, recency: 0.10}  # must add to 1
    tiers:                            # checked in order; a job gets the first tier whose bars it meets
      A: {title: 0.70, requirements: 0.50, experience: 0.75}
      B: {title: 0.50, requirements: 0.35, experience: 0.50}
    shortlist: {min_title_score: 0.40}    # also the floor for tier C
    title:
      overlap_weight: 0.5            # embedding weight = 1 - this
      rescale: {low: 0.70, high: 0.90}
      fit_weights: {core: 1.0, adjacent: 0.8, stretch: 0.6}
      past_title_weights: {most_recent: 0.9, older: 0.7}
      abbreviations: {sr: senior, ...}
      spelling_merges:               # applied in this order, before splitting into words
        - ['front[\s-]?end', frontend]
        - ['back[\s-]?end', backend]
        - ['full[\s-]?stack', fullstack]
      level_words: {intern: intern, "1": junior, ...}
      noise_words: [remote, hybrid, "on", ...]
      bracket_pattern: '\(.*?\)|\[.*?\]'      # "(Remote)", "[Contract]" removed first
      token_pattern: '[a-z0-9+#]+'           # what counts as a word (keeps c++, c#)
      drop_word_pattern: 'l\d+|\d{2,}|years?'   # grade codes (L4), numbers, "years"
    requirements:
      keyword_weight: 0.7            # embedding weight = 1 - this
      min_skill_count: 3
      rescale: {low: 0.55, high: 0.75}
      fallback_chars: 3000           # used when no requirements heading is found
      heading_max_chars: 60          # a longer line is a sentence, not a heading
      heading_strip_chars: ':*#-• '  # stripped from both ends of a line before the heading test
      alias_boundary_chars: 'A-Za-z0-9+#'   # a skill alias must not touch these on either side
      heading_pattern: 'requirement|qualification|what you(''ll| will)? (bring|need|have)|what we(''re| are)? looking for|...'
      end_heading_pattern: 'benefit|perks|...'
      evidence_weights: {used_in_experience: 1.0, used_in_project: 0.8, listed_only: 0.5}
      case_sensitive_aliases: [Go, R, Excel, MS Excel, Microsoft Excel]
      skills: {Python: [python], Go: [Go, golang], ...}     # the notebook's 89 skills
    recency: {full_days: 3, half_at_days: 30, old_score: 0.2}
    experience:
      missing_max_adds: 4
      under_penalty_per_year: 0.25
      over_penalty_per_year: 0.10
      over_floor: 0.30
      neutral_score: 0.70
      confidence: {stated: 1.0, description: 0.9, title_level: 0.7, similar_titles: 0.6}
      level_years: {intern: [0, 1], junior: [0, 2], mid: [2, 5], senior: [5, 10],
                    lead: [6, 12], staff: [8, 15], principal: [10, 20]}
      seniority_years: {intern: 0, entry: 0.5, junior: 1.5, mid: 4, senior: 7, staff: 10,
                        principal: 13, manager: 8, director: 13, executive: 16}
      unknown_seniority_years: 3     # resume years when neither years nor seniority is known
      missing_min_years: 0           # job band low end when only a maximum is known
      similar_titles: {min_cosine: 0.85, neighbours: 10}
      description:                   # reading "3-5 years of experience" from job text
        years_pattern: '(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*(\d{1,2})\s*\+?\s*)?(?:years?|yrs?)\b'
        sentence_split_pattern: '[.\n;•]'   # how description text is cut into sentences
        context_pattern: 'experience|exp\b'   # the sentence must also contain this
        fresher_pattern: '\bfreshers?\b|no (prior )?experience (is )?(required|needed)|entry[- ]level|recent graduates?'
        fresher_years: [0, 2]
        max_sentence_chars: 400      # longer "sentences" are lists or boilerplate: skipped
        max_min_years: 25            # "40 years" is a company's age, not a requirement
        max_max_years: 30
    ```

    All regex patterns are compiled with `re.IGNORECASE`. Skill aliases match
    case-insensitively, except the aliases listed in `requirements.case_sensitive_aliases`,
    which match exactly (`Go` is not `go`).

    The `skills`, `abbreviations` and `level_words` mappings, the `spelling_merges` and
    `noise_words` lists, and every pattern are written out in full from the notebook, **adjusted for YAML, not pasted as they are**.
    YAML reads some bare values as other types, and the config check would then reject the file:

    *   `on`, `off`, `yes`, `no`, `true`, `false`, `null` and `~` as words become booleans or null:
        write them quoted (`noise_words: [remote, hybrid, "on", ...]`).
    *   Numeric keys become integers: write `level_words` keys quoted (`"1": junior`, `"2": mid`).
    *   Regex patterns go in single quotes so backslashes are kept (`'\bfreshers?\b'`). Inside
        single quotes YAML ends the string at an apostrophe, so every apostrophe in a pattern is
        written twice: the notebook's `what you('ll| will)?` becomes `what you(''ll| will)?`,
        and YAML reads it back as one apostrophe. This affects `heading_pattern` (`you'll`,
        `we're`); check every other pattern for `'` when copying.
    *   The notebook builds `heading_pattern` and `end_heading_pattern` from several Python
        strings placed next to each other. In YAML each becomes **one line**, the parts joined
        with nothing between them (no block scalar such as `>`, which would insert spaces and
        change the pattern).
    *   Phase 1's check loads the file and compiles every pattern, so a quoting mistake shows
        as `file: invalid YAML at line <n>` or a pattern error before any run.

    Every word list and key in the file is a string. The config check (file 4) rejects a
    non-string entry with its key path, so a missed quote shows as
    `title.noise_words[12]: must be a string, got true` instead of a silent mismatch.

#### 2. `backend/jobhunt/settings.py` (Modify)

*   **Type / Scope**: Python settings.
*   **Proposed Changes**: Add `scoring_config_file: Path = REPO_ROOT / "scoring.yaml"`,
    `embeddings_db: Path = REPO_ROOT / "data" / "embeddings.db"` (a field default cannot refer
    to `data_dir`; this is the same pattern `database_url` uses), and
    `fastembed_cache: Path = Path.home() / ".cache" / "fastembed"`. All overridable with the
    `JOBHUNT_` prefix, as the other settings are.

#### 3. `backend/jobhunt/matching/__init__.py` (Create)

*   **Type / Scope**: Python package marker.
*   **Proposed Changes**: Empty, plus a module docstring pointing to `docs/code/backend/jobhunt/matching/README.md`.

#### 4. `backend/jobhunt/matching/config.py` (Create)

*   **Type / Scope**: Python module: loading and checking the scoring config.
*   **Proposed Changes**:
    *   pydantic models mirroring file 1 (`ScoringConfig` with nested `TitleConfig`,
        `RequirementsConfig`, `ExperienceConfig`, ...), `extra="forbid"` so a misspelt key fails.
    *   Checks beyond types, each raising with a key path. "Scores and weights" below means
        every value under `weights`, `tiers`, `shortlist`, `*.rescale`, `*_weight`,
        `*_weights`, `confidence`, `old_score`, `neutral_score`, `over_floor` and
        `min_cosine`.
        *   **Exact key sets**: `weights` is exactly `title / requirements / experience /
            recency`; `tiers` is exactly `A / B`, each with `title / requirements / experience`;
            `fit_weights` is exactly `core / adjacent / stretch`; `past_title_weights` exactly
            `most_recent / older`; `evidence_weights` exactly `used_in_experience /
            used_in_project / listed_only`; `confidence` exactly `stated / description /
            title_level / similar_titles`. A missing or misspelt key fails at load time, not
            part-way through a run.
        *   **Scores and weights**: each within 0–1; `weights` add up to 1 within 0.001; every
            `rescale.low < rescale.high`; tier A's bars are each `>=` tier B's.
        *   **Days**: `recency.full_days >= 0`, `recency.half_at_days > recency.full_days`
            (the recency formula divides by their difference).
        *   **Counts and lengths**: positive whole numbers: `min_skill_count`, `neighbours`,
            `fallback_chars`, `requirements_max_chars`, `heading_max_chars`,
            `max_sentence_chars`.
        *   **Years**: `missing_max_adds`, `unknown_seniority_years`, `missing_min_years`,
            `max_min_years`, `max_max_years` and every `seniority_years` value `>= 0`;
            `max_min_years <= max_max_years`; every `level_years` and `fresher_years` pair has
            `0 <= low <= high`.
        *   **Penalties**: `under_penalty_per_year` and `over_penalty_per_year` `>= 0`.
        *   **Patterns**: every regex compiles with `re.IGNORECASE` (`heading_pattern`,
            `end_heading_pattern`, `bracket_pattern`, `token_pattern`, `drop_word_pattern`, the
            `spelling_merges` patterns, `sentence_split_pattern`, `years_pattern`,
            `context_pattern`, `fresher_pattern`); `years_pattern` has at least one group (the
            minimum years); `alias_boundary_chars` compiles inside `[...]`;
            `heading_strip_chars` is non-empty.
        *   **Lists**: every word list entry and key is a non-empty string; every skill has at
            least one alias; no alias belongs to two skills (compared case-insensitively,
            except entries of `case_sensitive_aliases`). The notebook let the last skill win;
            the backend rejects the file instead, so the result never depends on order.
        *   **Version**: `version == 1`.
    *   `class ConfigError(Exception)` with `key: str` and `message: str`; `str()` gives
        `"<key>: <message>"`.
    *   `load_config(path=None) -> LoadedConfig`, where `LoadedConfig` holds `config`,
        `raw_text`, `canonical_json` (`json.dumps(config.model_dump(mode="json"), sort_keys=True,
        separators=(",", ":"))`) and `sha256` of that JSON. Reads the file on every call (no cache).
        `match_configs.body` stores the dict (the JSON column), not the JSON string. Sorting
        keys reorders mappings, so nothing in the config may depend on mapping order: the one
        ordered setting, `spelling_merges`, is a list of `[pattern, replacement]` pairs, which
        keeps its order.
    *   Pydantic validation errors are converted to one `ConfigError` for the first error, with
        its location joined by dots and list indexes in brackets (`tiers.A.title`,
        `title.noise_words[12]`).
    *   Problems with the file itself are also a `ConfigError`, with key `file`, so they reach the
        user as the same 400 as CUJ 4 and never as a 500:
        *   file missing → `file: not found: <path>`
        *   YAML that does not parse → `file: invalid YAML at line <n>: <parser message>`
        *   empty file, or a top level that is not a mapping → `file: empty or not a mapping`
        *   file not readable (permissions, not UTF-8) → `file: cannot read: <reason>`

        `GET /scoring-config` uses the same `load_config`, so it reports these as
        `{ok: false, error}` instead of failing.

#### 5. `backend/jobhunt/matching/text.py` (Create)

*   **Type / Scope**: Python module: text rules, no numpy.
*   **Proposed Changes**: The notebook's text functions, taking their lists from the config:
    *   `normalize_title(title, cfg.title) -> tuple[str, str | None]` (core title, level).
    *   `requirements_section(text, cfg.requirements) -> str | None` and
        `requirements_text(text, cfg) -> str` (section, else the first `fallback_chars`).
    *   `class SkillMatcher` built from `cfg.requirements.skills` plus the resume's own skills
        (the notebook adds them to the dictionary), with `find(text) -> set[str]`. A resume
        skill whose name is already an alias of a dictionary skill maps to that skill and is
        not added again, so the run-time dictionary also has no alias on two skills.
    *   `years_from_description(text, cfg.experience.description) -> tuple[float, float | None] | None` (the notebook's
        looser search, including the fresher rule).
    *   Every function accepts `None` or a non-string and returns the empty result. (The
        notebook crashed on missing descriptions, which pandas gives as `NaN`; the notebook
        itself is not changed.)

#### 6. `backend/jobhunt/matching/vectors.py` (Create)

*   **Type / Scope**: Python module: the vector seam.
*   **Proposed Changes**:
    *   `class Embedder(Protocol)`: `model_name`, `dim`, `embed(texts) -> np.ndarray`.
    *   `class VectorStore(Protocol)`: `get`, `put`, `get_or_embed`, `all`, `nearest`, with the
        signatures in the Technical Plan. `get_or_embed` takes an optional
        `progress(done, total)` callback. `total` is the number of keys `get` did not return
        (the texts that must be embedded now), not all keys passed in; `done` counts those
        embedded so far. With nothing missing it calls `progress(0, 0)` once, so the stage still
        reads, for example, `embedding requirements 0/0`. It embeds in batches of 64, calling `put` after each
        batch, so vectors embedded before a crash stay in `embeddings.db`.
    *   `class FastEmbedEmbedder`: wraps `fastembed.TextEmbedding(model, cache_dir=settings.fastembed_cache)`;
        returns unit-length float32 rows.
    *   `class SqliteVecStore(path, model_name, dim)`: opens the file with `sqlean`, loads
        `sqlite_vec`, sets WAL. Creates on first use one `vec0` table per kind:
        `vec_<kind>_<model slug>(key TEXT PRIMARY KEY, embedding float[<dim>] distance_metric=cosine)`.
        The model slug is the part of the model name after the last `/`, lowercased, with every
        character that is not a letter or digit replaced by `_` (`BAAI/bge-small-en-v1.5` →
        `bge_small_en_v1_5`).
        `put` deletes the batch's keys, then inserts them, in one transaction (vec0 tables do
        not support `INSERT OR REPLACE`; see "When vectors are deleted" in the Technical Plan). `get` reads by key in chunks of 500 keys. `all` reads every
        row of the kind. `nearest(kind, vector, k, allowed_keys=None)`: without `allowed_keys`,
        a `vec0` `MATCH ... AND k = ?` query; with `allowed_keys`, exact cosine in numpy over
        `get(kind, allowed_keys)`. (vec0 can filter a `MATCH` only on its own metadata
        columns, not on a list of keys passed in, so the filtered case is done in numpy.) Returns
        `[(key, cosine)]` with cosine = 1 − distance.
    *   `make_embedder(cfg)` and `make_store(cfg, embedder)`: the only places that name the
        concrete classes. A later vector database adds a class and a branch here.

#### 7. `backend/jobhunt/matching/scores.py` (Create)

*   **Type / Scope**: Python module: pure scoring functions over numpy arrays and dicts.
*   **Proposed Changes**: No database access, no file access; each function takes the config part
    it needs.
    *   `resume_titles(parsed, cfg) -> list[ResumeTitle(title, core, weight, source)]` (target
        roles by fit, most recent non-internship title, older titles; dedupe by core keeping the
        highest weight).
    *   `overlap(job_core, resume_core) -> float`, `rescale(x, low, high)`.
    *   `title_scores(job_cores, job_vecs, resume_titles, resume_vecs, cfg) -> dict[core, TitleScore]`
        (score, overlap, embedding part, matched resume title).
    *   `candidate_skill_weights(resume_skills, matcher, cfg) -> dict[skill, weight]`.
    *   `keyword_score(job_skills, weights, min_count) -> float | None`.
    *   `requirement_score(keyword, embedding, cfg) -> float`.
    *   `recency_score(age_days, cfg) -> float`.
    *   `candidate_years(computed, inferred, cfg) -> float`: `computed` is the resume's
        `computed` JSON and `inferred` its `parsed["inferred"]` (the model's judgement). Uses
        `computed.years_experience` when present, else `seniority_years[inferred.seniority]`,
        else `unknown_seniority_years`.
    *   `band_score(years, lo, hi, cfg) -> float` and
        `experience_score(years, band, source, cfg) -> float` (the band score blended toward
        `neutral_score` by the source's confidence; `neutral_score` when the source is
        `unknown`).
    *   `tier(title, req, exp, cfg) -> "A" | "B" | "C"` and `weighted(scores, cfg) -> float`.

#### 8. `backend/jobhunt/matching/run.py` (Create)

*   **Type / Scope**: Python module: one run from start to finish.
*   **Proposed Changes**: `execute(run_id: int) -> None`, called by file 9. The step numbers
    match the data-flow diagram in the Technical Plan. Each step sets `match_runs.stage` to the
    text shown in quotes and commits, so the page can show progress.
    0.  **Claim the run.** Load the `match_runs` row. If its status is not `queued` (for
        example, recovery already marked it `failed`), exit without changing it. Otherwise set
        `status='running'`, `started_at=utcnow()`, stage `"starting"`.
    1.  **Load the resume and config** (stage `"loading resume"`). Load the resume (`parsed`,
        `computed`) and the stored config (`match_configs.body`, parsed back into
        `ScoringConfig`: the run uses the config recorded when it was created, not the file as
        it is now). Then check for degenerate resumes, before any job is loaded:
        *   No titles to match (no target roles and no non-internship job title): the run fails
            with error `resume has no titles to match`.
        *   No experience entries: the requirements embedding part is skipped for every job;
            `req_embedding` is stored as null and `req_score` is the keyword score alone. If the
            keyword score is also null (no dictionary skill found in the requirements text),
            `req_score` is 0.
    2.  **Title scores** (stage `"loading jobs"`, then `"embedding titles n/N"` while it embeds,
        then `"scoring titles"`).
        *   Load active jobs without the `description_text` column: `id, company_name,
            role_title, sort_date, experience_min_years, experience_max_years`. Count them
            into `active_jobs`.
        *   Normalise every title to its core and level word. As in the notebook, when every
            word is removed the core falls back to the cleaned title itself (this is behaviour,
            not a tunable value, so it stays in code). Skip jobs whose `role_title` is empty, or
            whose core is still empty after that (not scored, not stored).
        *   `store.get_or_embed("title", ...)` for all distinct job cores. The resume's own
            title cores are embedded directly and not stored (a handful of texts).
        *   Title score per distinct core, then per job.
    3.  **Shortlist** (stage `"shortlisting"`). Title scores are rounded to 3 decimals first
        (as the notebook does), then jobs with `title_score >=
        shortlist.min_title_score`; store the count in `shortlisted`.
    4.  **Requirements scores** (stage `"loading descriptions"`, then `"embedding requirements
        n/N"`, then `"scoring requirements"`).
        *   Load `description_text` for the shortlist only, in chunks of 500 ids.
        *   Requirements text: the section under a requirements heading, else the first
            `fallback_chars` characters.
        *   Skills are found in the whole requirements text. `skills_matched` lists the job's
            skills the resume has, `skills_missing` those it lacks; the keyword score uses the
            resume's evidence weights.
        *   The text is then cut to `requirements_max_chars` and embedded with
            `get_or_embed("requirements", key = sha256(cut text))`.
        *   **Empty text** (no description, or nothing left after `strip()`): nothing is
            embedded and no key is made; `req_embedding` is null, `req_score` is the keyword
            score, or 0 when that is null too.
        *   Embedding score: the highest cosine between the job's requirements vector and the
            resume's experience entries, rescaled with `requirements.rescale`. Each entry's
            text is `f"{title}. {description or ''} {' '.join(bullets)}"`, as in the notebook,
            for every entry including internships, cut to `requirements_max_chars` (since 2026-12-18 its
            own `experience_max_chars`), embedded
            directly and not stored.
    5.  **Recency** (stage `"scoring recency"`). `age_days` = the run's `match_day` minus
        `sort_date` (a `Date` column, no time zone involved), clipped at 0 (a date in the future counts as today). Using
        `match_day` rather than the clock keeps every job in one run on the same "today", even
        if the run crosses midnight. No `sort_date` → `age_days` null and
        `recency_score = recency.old_score`.
    6.  **Experience** (stage `"experience"`). For each shortlisted job, the band comes from the
        first of these sources that yields one: `stated`, `description`, `title_level`,
        `similar_titles`. If none does, `exp_source` is `unknown`.
        *   **The similar-titles pool** is built from **every active job**, not only the
            shortlist, using the years each job got from `stated` or `title_level`. Title-level
            years cost nothing: every job's level word is already known from step 2. For each
            core title in the pool, keep the median `exp_min` and the median `exp_max` (ignoring
            missing values).
        *   **Difference from the notebook**: the notebook's pool also held `description` years
            for all jobs. The backend parses descriptions only for the shortlist, so pool entries
            that only the description could give are missing; `stated` and `title_level` years,
            the large majority, are kept.
        *   **The lookup, done once per run**: read the pool's title vectors with one
            `store.get("title", pool_cores)`, put the shortlisted cores that still lack years in
            one matrix, and compute all cosines with one matrix product. For each core: take the
            `similar_titles.neighbours` highest cosines, keep those `>= similar_titles.min_cosine`,
            and take the median of their `exp_min` and of their `exp_max`, ignoring missing
            values. No neighbour left → `unknown`. `store.nearest` is not used here (calling it
            once per core would read the pool from disk hundreds of times).
    7.  **Tiers** (stage `"tiering"`). Round each of the four scores to 3 decimals, then tier
        and weighted score for each shortlisted job; the weighted `score` is rounded to 3 too.
    8.  **New tags** (stage `"new tags"`). Load `{job_id: first_matched_on}` from
        `match_first_seen` for this resume. For each tier A/B row: not in it → `new_in_run =
        new_in_day = true`; in it with `first_matched_on == match_day` → `new_in_run = false`,
        `new_in_day = true`; else both false. Tier C: both false.
    9.  **Write** (stage `"saving"`). In one transaction: insert all `match_results` rows
        (bulk insert); insert one `match_first_seen` row for every row with `new_in_run = true`
        (`first_matched_on = match_day`, `first_matched_at = finished_at`, this run's id, score,
        tier); set counts (`tier_a/b/c`, `new_in_run`, `new_in_day`), `finished_at`,
        `status='ok'`, `stage=None`. Only one match runs at a time, so no other run can insert
        the same job between step 8 and this commit; the primary key `(resume_id, job_id)` still
        rejects a duplicate.

    **On any exception or stop** in steps 1–9, including the step-1 resume checks (which
    raise): the handler catches `BaseException`, not only `Exception`, because a stop request
    arrives as `SystemExit` (file 9) and `KeyboardInterrupt` is also a `BaseException`, as
    `jobhunt/scrape.py` already handles. It rolls back the open transaction (stage updates
    committed earlier stay), sets `status='failed'`, `error` (`stopped (SIGTERM)` for
    `SystemExit`, `stopped (Ctrl-C)` for `KeyboardInterrupt`, otherwise the exception text),
    `finished_at`, `stage=None`, commits, then re-raises so the process exit code is right.

#### 9. `backend/jobhunt/matching/__main__.py` (Create)

*   **Type / Scope**: Python CLI entry point.
*   **Proposed Changes**: `python -m jobhunt.matching --run <id>`: logs to stdout/stderr only,
    which the launcher sends to `data/logs/match-<id>.log` (it does not write to
    `scrape.log`). Installs a SIGTERM handler that exits through `sys.exit(143)`, as
    `jobhunt.scrape` does, so a stop request runs the exception path of file 8 and marks the run
    `failed`. Calls `run.execute(id)`. Exit codes: 0 when the run ends `ok`; 0 when step 0
    finds the run not `queued` and leaves it alone; 1 when it ends `failed` from an error;
    143 after SIGTERM (run marked `failed`).

#### 10. `backend/jobhunt/matching/launcher.py` (Create)

*   **Type / Scope**: Python module: starting and recovering match processes.
*   **Proposed Changes**:
    *   Module state, the same pattern as `api/launcher.py` with a different key:
        `_lock = threading.Lock()` and
        `_procs: dict[int, subprocess.Popen]` (run id → the child's process handle).
    *   `class AlreadyRunning(Exception)` carrying the running run.
    *   `start(session, resume_id) -> MatchRun`. 404 and "not extracted" are checked by the
        API. The whole function body runs inside `with _lock:`, so two requests at the same
        moment cannot both pass the busy check:
        1.  `load_config()` (raises `ConfigError`).
        2.  Busy check: raise `AlreadyRunning` if any run in `_procs` has `poll() is None`, or
            any `match_runs` row is `queued`/`running` and `is_alive(run)` is true.
        3.  Upsert `match_configs` by hash.
        4.  Work out `reason`, the rule in the Technical Plan: `config_change` when an earlier `ok` run of this resume has the same `match_day` and the latest such run has a different `config_hash`; otherwise `manual` (including when there is no earlier `ok` run that day). Failed, queued and running runs are ignored.
        5.  Insert the `match_runs` row (`queued`, `match_day=date.today()`,
            `embedding_model`, resume `schema_version` and `extracted_at`, `created_at`);
            commit.
        6.  `Popen([sys.executable, "-m", "jobhunt.matching", "--run", str(id)],
            cwd=REPO_ROOT/"backend", start_new_session=True, stdout/stderr to
            settings.data_dir/"logs"/f"match-{id}.log")` (the folder is created if missing);
            put the handle in `_procs`; store `pid`; commit.
    *   `is_alive(run) -> bool`. It trusts the pid without a host check, so one database must
        not be shared by backends on two machines or containers at once (for example Docker
        and a local backend both using `./data`): one would mark the other's runs
        `interrupted`. The scrape side avoids this with `host`; matching does not need it
        while one backend uses the database. In this order:
        1.  If the run id is in `_procs`: `proc.poll() is None`. `poll()` also collects a child
            that has died, so it never lingers as a zombie that `os.kill` would call alive.
            Finished handles are removed from `_procs`.
        2.  Else, if `pid` is set: `checkpoint._pid_alive(pid, "jobhunt.matching")`, which also
            checks the process's command line, so a pid reused by another program after a
            reboot does not count. (This is the case after a backend restart, when `_procs` is
            empty.)
        3.  Else (`pid` still null: the row was inserted but `Popen` has not returned yet):
            alive if `created_at` is under 1 minute ago.
    *   `recover(session)`: every `queued`/`running` run for which `is_alive(run)` is false →
        `failed`, `error='interrupted'`, `finished_at=now`.

#### 10a. `backend/jobhunt/checkpoint.py` (Modify)

*   **Type / Scope**: Python module, scrape checkpoints.
*   **Proposed Changes**: `_pid_alive(pid)` gains a parameter, `_pid_alive(pid, module="jobhunt.scrape")`,
    and checks for that module name in the command line instead of the fixed `"jobhunt.scrape"`.
    Existing callers are unchanged (default value). The matching launcher passes
    `"jobhunt.matching"`.

#### 11. `backend/jobhunt/models.py` (Modify)

*   **Type / Scope**: SQLAlchemy models.
*   **Proposed Changes**: Four classes, in the style of `ResumeProfile`. Conventions:
    *   Timestamps are naive UTC from `util.utcnow()`, like every other table.
    *   `match_day` is the one exception: a `Date` in the backend machine's local time
        (`date.today()`), because "today" means the user's day.
    *   Every `Float` score column (`score`, the four scores and their parts `title_overlap`,
        `title_emb`, `req_keyword`, `req_embedding`) is in 0..1 and rounded to 3 decimals before
        storing. The four scores are rounded before tiering, so the stored values are the ones
        the tier was decided on.
    *   Text with a fixed set of values is `String(16)`, with the allowed values listed in a
        comment, as `ResumeProfile.status` does. No database CHECK constraints (the codebase
        uses none).

    **`MatchConfig`** (`match_configs`): one row per distinct config.

    | Column | Type | Null | Notes |
    |---|---|---|---|
    | `hash` | String(64) | no | primary key; SHA-256 hex of the canonical JSON |
    | `body` | JSON | no | the checked config as canonical JSON |
    | `raw_text` | Text | no | the file exactly as read, comments included |
    | `created_at` | DateTime | no | when the first run that used this config was created (UTC) |

    **`MatchRun`** (`match_runs`): one row per run.

    | Column | Type | Null | Notes |
    |---|---|---|---|
    | `id` | Integer | no | primary key |
    | `resume_id` | Integer | no | FK `resume_profiles.id` (`ON DELETE CASCADE`) |
    | `match_day` | Date | no | local date the run was created |
    | `reason` | String(16) | no | `manual` / `config_change` (later `after_scrape`) |
    | `status` | String(16) | no | `queued` / `running` / `ok` / `failed` |
    | `stage` | String(128) | yes | progress text; null when not running |
    | `error` | Text | yes | set when `failed`; `interrupted` for a dead process |
    | `config_hash` | String(64) | no | FK `match_configs.hash` |
    | `embedding_model` | String(128) | no | copied from the config at start |
    | `resume_schema_version` | Integer | yes | resume's `schema_version` at start |
    | `resume_extracted_at` | DateTime | yes | resume's `extracted_at` at start |
    | `pid` | Integer | yes | child process; null until `Popen` returns |
    | `active_jobs` | Integer | yes | set in file 8 step 2; null before |
    | `shortlisted` | Integer | yes | set in file 8 step 3; null before |
    | `tier_a`, `tier_b`, `tier_c` | Integer | yes | set when `ok` |
    | `new_in_run`, `new_in_day` | Integer | yes | set when `ok` |
    | `created_at` | DateTime | no | |
    | `started_at` | DateTime | yes | set when the child sets `running` |
    | `finished_at` | DateTime | yes | set on `ok` or `failed` |

    Indexes: `(resume_id, match_day)`, `(status)`.

    **`MatchResult`** (`match_results`): one row per shortlisted job per run.

    | Column | Type | Null | Notes |
    |---|---|---|---|
    | `run_id` | Integer | no | PK part; FK `match_runs.id` (`ON DELETE CASCADE`) |
    | `job_id` | Integer | no | PK part; FK `jobs.id` |
    | `tier` | String(1) | no | `A` / `B` / `C` |
    | `score` | Float | no | weighted score |
    | `title_score` | Float | no | |
    | `title_overlap` | Float | no | |
    | `title_emb` | Float | no | rescaled embedding part |
    | `matched_resume_title` | String(255) | no | resume title that gave the best score |
    | `req_score` | Float | no | 0 when nothing could be measured |
    | `req_keyword` | Float | yes | null when no dictionary skill is found in the job's requirements text (otherwise the sum is divided by `max(skills found, requirements.min_skill_count)`) |
    | `req_embedding` | Float | yes | null when the resume has no experience entries, or the job's requirements text is empty |
    | `skills_matched` | JSON | no | list of skill names, may be empty |
    | `skills_missing` | JSON | no | list of skill names, may be empty |
    | `exp_score` | Float | no | the run config's `experience.neutral_score` when `exp_source` is `unknown` |
    | `exp_min` | Float | yes | null when `unknown` |
    | `exp_max` | Float | yes | null when unknown or open-ended |
    | `exp_source` | String(16) | no | `stated` / `description` / `title_level` / `similar_titles` / `unknown` |
    | `recency_score` | Float | no | |
    | `age_days` | Integer | yes | null when the job has no date; clipped at 0 |
    | `new_in_run` | Boolean | no | always false for tier C |
    | `new_in_day` | Boolean | no | always false for tier C |

    Index: `(run_id, tier, score)`.

    **`MatchFirstSeen`** (`match_first_seen`): one row per resume and job, the first time the job
    was matched (tier A or B) for that resume. Inserted only, never updated.

    | Column | Type | Null | Notes |
    |---|---|---|---|
    | `resume_id` | Integer | no | PK part; FK `resume_profiles.id` (`ON DELETE CASCADE`) |
    | `job_id` | Integer | no | PK part; FK `jobs.id` |
    | `first_matched_on` | Date | no | the first matching run's `match_day` (local date) |
    | `first_matched_at` | DateTime | no | that run's `finished_at` (UTC) |
    | `run_id` | Integer | no | FK `match_runs.id`; the run that first matched it |
    | `score` | Float | no | weighted score in that run |
    | `tier` | String(1) | no | `A` / `B` in that run |

    Index: `(resume_id, first_matched_on)`.

    Deleting a resume (no endpoint does this today) would delete its runs, their results and its
    `match_first_seen` rows:
    `PRAGMA foreign_keys=ON` is already set in `db.py`, so the cascade works. `match_configs` rows are
    never deleted: they are the record.

#### 12. `backend/alembic/versions/d2a4c6e8f0b1_match_runs.py` (Create)

*   **Type / Scope**: Alembic migration, `down_revision = "c9f5a7b1e4d3"`.
*   **Proposed Changes**: Create the four tables and indexes; downgrade drops them in reverse order.

#### 13. `backend/jobhunt/api/matches.py` (Create)

*   **Type / Scope**: FastAPI router, `tags=["matches"]`.
*   **Proposed Changes**:
    *   The module imports `matching.config` and `matching.launcher` only. It never imports
        `matching.vectors` or `fastembed`, so the API process does not load `onnxruntime`.
    *   Unknown resume or run id → 404 (`"No such resume"`, the text `api/resumes.py` already
        uses, and `"No such run"`).
    *   `GET /scoring-config` → `{ok: true, hash}` or `{ok: false, error: "<key>: <message>"}`.
        Lets the page show a config problem before the user clicks.
    *   `POST /resumes/{id}/matches` → 202 with the same body as `GET /matches/{run_id}` for
        the new run. 404 unknown resume; 409
        `"Extract the resume first"` if status is not `ok`; 400 with the `ConfigError` text;
        409 on `AlreadyRunning`, raised as `HTTPException(409, str(e))` like the scrape 409 in
        `api/admin.py`, so the body is `{"detail": "<sentence>"}`. The sentence is built by
        `AlreadyRunning`: `a match is already running: resume <id>, run <id> (<stage>)`, with
        the run's status (`queued`) in place of the stage while `stage` is null.
        No separate fields: the page shows the sentence, and for the resume on screen it
        already shows the active run from `GET /resumes/{id}/matches`.
    *   `GET /resumes/{id}/matches` → `{active_run_id, days: [{match_day, result_run_id,
        new_today, runs: [RunSummary]}]}`, newest day first, runs newest first.
        *   `active_run_id`: the `queued`/`running` run of any resume, or null (one match runs at
            a time), so the page knows what to poll.
        *   `result_run_id`: the latest `ok` run of that day, or null when the day has none.
        *   `new_today`: `count(*)` of `match_first_seen` rows for this resume and day. It is not
            the sum of the runs' `new_in_day` counts, which would miss a job first matched by an
            earlier run that day and dropped by a later one.
        *   `RunSummary`: `id`, `reason`, `status`, `stage`, `error`, `active_jobs`,
            `shortlisted`, `tier_a`, `tier_b`, `tier_c`, `new_in_run`, `new_in_day`,
            `config_hash`, `created_at`, `finished_at`, `duration_s` (`finished_at −
            started_at`, null until finished).
    *   `GET /matches/{run_id}` → run fields, `resume_name` (the resume's filename, for the page
        header) and `config: {hash, body, raw_text, is_current}`
        (`is_current` compares with the file's hash now, `false` if the file fails to load). Before
        answering, if the run is `queued`/`running` and `is_alive(run)` (file 10) is false,
        mark it `failed` / `interrupted` exactly as `recover` does, so the page never waits on a
        dead run.
    *   `GET /resumes/{id}/new?day=YYYY-MM-DD&remote=true&page=1&page_size=100` → `{day,
        total, page, page_size, items}`. This is the day-level "New today" list.
        *   `day` is required (missing or not a date → 422, FastAPI's own check).
        *   Items: every `match_first_seen` row of that resume and day, with `run_id` and
            `first_matched_at`, joined with the first matching run's `match_results` row (the
            four scores, skills) and the same job fields as `/results`.
        *   `remote=true` keeps only `workplace_type = 'remote'`. No tier or "new" filter: every
            row is tier A or B and new by definition.
        *   Order: tier, `score` descending, `job_id`. Paging as `/results`.
    *   `GET /matches/{run_id}/results?tier=A&tier=B&new=run&remote=true&page=1&page_size=100`
        → `{total, page, page_size, items}`.
        *   `tier` is repeated once per value; with no `tier`, A and B are returned.
        *   `new` accepts only `run` (rows with `new_in_run`); any other value → 400
            `"new must be 'run'"`. "New today" is the separate `/new` endpoint.
        *   `page` is 1-based, default 1; `page_size` default 100, at most 200 (as `GET /jobs`).
        *   Items are `match_results` columns plus `company_name`, `role_title`, `location_raw`,
            `workplace_type`, `sort_date`, `apply_url` joined from `jobs`.
        *   Order: tier, `score` descending, `recency_score` descending, `job_id`.

#### 14. `backend/jobhunt/main.py` (Modify)

*   **Type / Scope**: App wiring.
*   **Proposed Changes**: `app.include_router(matches.router)`; in `lifespan`, call
    `matching.launcher.recover` once at start-up regardless of `auto_resume` (match recovery only
    marks runs failed; it never starts processes).

#### 15. `backend/jobhunt/api/scheduler.py` (Modify)

*   **Type / Scope**: Scheduler tick.
*   **Proposed Changes**: Import as `from jobhunt.matching import launcher as match_launcher`
    (the module already imports the scrape `launcher`). `_recover()` also calls
    `match_launcher.recover(s)`, inside its own `try` so a matching error cannot stop scrape
    recovery. Like scrape recovery, this runs only when `auto_resume` is on; start-up recovery
    (file 14) and the status check in `GET /matches/{run_id}` cover the case when it is off.

#### 16. `backend/pyproject.toml` and `backend/uv.lock` (Modify)

*   **Type / Scope**: Dependencies.
*   **Proposed Changes**: Move `fastembed` (`>=0.9.1`) from the `notebook` group to
    `dependencies`; add `sqlite-vec>=0.1.9` (the version checked on this machine), `sqlean.py`
    (at the version `uv add` resolves, pinned by the lock) and `numpy>=2` (used directly by the
    scoring code, so declared rather than taken from `fastembed`). `pandas`, `ipykernel`, `jupyterlab`,
    `nbclient` stay in `notebook`. Regenerate the lock with `uv lock`.

#### 17. `.gitignore` (Modify)

*   **Type / Scope**: Git.
*   **Proposed Changes**: Add `data/embeddings.db*` and `data/fastembed/`. Match logs need no
    entry: `*.log` is already ignored.

#### 17a. `docker-compose.yml` (Modify)

*   **Type / Scope**: Container setup.
*   **Proposed Changes**: The backend image is built from `backend/` only, so it has no
    `scoring.yaml`, and the model cache is lost with each new container. In the `backend`
    service:
    *   volume `./scoring.yaml:/app/scoring.yaml:ro` and environment
        `JOBHUNT_SCORING_CONFIG_FILE: /app/scoring.yaml`, as `config.yaml` is done today;
    *   environment `JOBHUNT_FASTEMBED_CACHE: /app/data/fastembed` so the 64 MB model is kept
        in the existing `./data` volume and downloaded once per machine, not once per container
        (`data/fastembed/` is added to `.gitignore` in file 17).

    `JOBHUNT_EMBEDDINGS_DB` needs no entry: its default sits under `data/`, which is mounted.

#### 18. `frontend/src/lib/matches.ts` (Create)

*   **Type / Scope**: TypeScript API client and types.
*   **Proposed Changes**: Types `MatchRunSummary`, `MatchRun`, `MatchDay`, `MatchResult`,
    `MatchNewItem`, `ScoringConfigStatus`; functions `startMatch(resumeId)`,
    `getMatchDays(resumeId)`, `getMatchRun(runId)`, `getMatchResults(runId, filters)`,
    `getNewOnDay(resumeId, day, {remote, page})`, `getScoringConfig()`. All calls go through the
    shared `api()` / `send()` helpers in `lib/api.ts`. Errors therefore arrive as
    `Error("<status>: <detail>")`. A helper `errorText(e)` removes only the status prefix, up to
    the **first** `": "`, and keeps the rest unchanged, because the detail itself can contain
    `": "` (`weights: must add up to 1, got 1.1`). No other fields are read from error bodies.

#### 19. `frontend/src/components/ui.tsx` (Modify)

*   **Type / Scope**: Shared UI components.
*   **Proposed Changes**:
    *   Add `RemoteBadge({ workplace })`: renders the existing `Badge` with the text "Remote" and
        a colour class when `workplace === 'remote'`, nothing otherwise.
    *   Move `Card` and `Stat` here from `pages/Resumes.tsx` (where they are local and not
        exported), unchanged, and export them. `Resumes.tsx` imports them from here (file 20),
        and `MatchRun.tsx` uses them for its header and counts (file 21).

#### 20. `frontend/src/pages/Resumes.tsx` (Modify)

*   **Type / Scope**: React page.
*   **Proposed Changes**: Import `Card` and `Stat` from `components/ui.tsx` instead of
    defining them locally (file 19). In the extracted resume view, a "Matches" card:
    *   "Find matching jobs" button (disabled with the reason while a run is queued/running, or
        when `GET /scoring-config` reports an error, which is shown under the button).
    *   **Config status is fetched again** when the page loads, when the browser window regains
        focus, and after every POST (success or error). So fixing `scoring.yaml` and switching
        back to the browser enables the button without a reload.
    *   **POST errors** (400 config error, 409 refusals) are shown under the button with
        `errorText`. On 202 the page opens the new run's page.
    *   **Polling:** while `active_run_id` is set, poll `GET /matches/{active_run_id}` every
        2 seconds (that call also marks a dead run `interrupted`) and show its status and
        `stage`. When it ends (`ok` or `failed`), stop polling and reload the day list once.
    *   List of match days, newest first; under each day its runs (time, reason badge, status,
        A/B/C counts, new-in-run count, config hash first 8 characters), the day's result
        marked, and the day's "new today" count from `match_first_seen`. Each run links to the
        run page.

#### 21. `frontend/src/pages/MatchRun.tsx` (Create)

*   **Type / Scope**: React page at `/resumes/:id/matches/:runId`.
*   **Proposed Changes**:
    *   Header (`Card` and `Stat` from `components/ui.tsx`): resume name, match day, reason, status, duration, counts, config hash with a
        "not the current config" note when `is_current` is false; a toggle showing the run's
        `raw_text` config.
    *   **Polling:** while the run is `queued` or `running`, poll `GET /matches/{run_id}` every
        2 seconds and show status and `stage`; stop on `ok` or `failed`. On `ok`, load the
        results once.
    *   Filters: tier (A / B / C checkboxes, A and B on by default), "New in run", "Remote only".
        A separate "New today" view switches the table to `getNewOnDay(resume, match_day)`:
        every job first matched that day, with the run and time that first matched it,
        including jobs an earlier run that day found and this run no longer has. In this view
        the tier and "New in run" filters are hidden; "Remote only" still applies.
    *   Filters, view and page go into the URL query (`tier`, `new`, `remote`, `view`, `page`).
        The page reads and writes these itself; `lib/filters.ts` is not changed (its keys are
        the Jobs page's).
    *   Table: tier, score, company, title (links to `/jobs/:jobId`), `RemoteBadge`, the four
        scores, matched skills (green) and missing skills (red), age in days, experience source,
        "new in run" / "new today" tags. 100 rows per page, with the existing `Pager` component.

#### 22. `frontend/src/App.tsx` (Modify)

*   **Type / Scope**: Routes.
*   **Proposed Changes**: Add `<Route path="/resumes/:id/matches/:runId" element={<MatchRun />} />`.
    The Resumes tab stays highlighted (its `NavLink` already uses `end` only for `/`).

#### 23. `frontend/src/pages/Jobs.tsx` (Modify)

*   **Type / Scope**: React page.
*   **Proposed Changes**: In a job row, show `RemoteBadge` instead of the plain capitalised
    `workplace_type` text when it is `remote`; hybrid and onsite keep the plain text.

#### 24. `frontend/src/pages/JobDetail.tsx` (Modify)

*   **Type / Scope**: React page.
*   **Proposed Changes**: The "Workplace" field shows `RemoteBadge` when remote, plain text otherwise.

#### 25. `docs/system-design.md` (Modify)

*   **Type / Scope**: Documentation.
*   **Proposed Changes**: Section 1, "What this system is (and is not)", says matching resumes
    is not part of this system; change it to describe resume extraction and job matching as in
    scope. Add matching to the
    component table and a short section: config file, run lifecycle (`queued → running → ok |
    failed`), match days, first matches and new tags, the child process, recovery. The
    architecture diagram shows an external "Matching service" fed by `GET /feed/jobs`: add the
    in-app matching next to it and keep the feed (it still serves outside consumers). Update the
    mention of "re-matching" in section 9.3 ("Things that keep it cheap") and of "the matching
    service" in section 11 ("Policy and safety") so they do not suggest matching happens only
    outside.

#### 26. `docs/database-design.md` (Modify)

*   **Type / Scope**: Documentation.
*   **Proposed Changes**:
    *   Sections for `match_configs`, `match_runs`, `match_results` and `match_first_seen` in
        §3, their indexes in §4, the ER diagram in §2, the per-run size in §8, and a note that
        vectors live in `data/embeddings.db`, outside this database.
    *   **Added scope:** a §3 section for `resume_profiles`, which the document does not
        describe today. It is needed because the new tables point to it.

#### 27. `docs/code/backend/jobhunt/matching/` (Create, one page per module)

*   **Type / Scope**: Code documentation, following the `docs/code/` rule of one page per
    source file.
*   **Proposed Changes**:
    *   `README.md`: the package overview: the run steps, the two vector interfaces and how to
        add a store, and a pointer to `scoring.yaml`.
    *   `__init__.md`, `__main__.md`, `config.md`, `text.md`, `vectors.md`, `scores.md`,
        `run.md`, `launcher.md`: one page each for files 3–10 (not 10a, which is outside the
        package), saying what the module does and
        listing its public functions.

#### 27a. Existing `docs/code/` pages for modified files (Modify or Create)

*   **Type / Scope**: Code documentation.
*   **Proposed Changes**: Each source file this plan changes gets its page updated:
    *   Backend (Modify): `settings.md` (three new settings), `models.md` (four tables),
        `main.md` (router and start-up recovery), `checkpoint.md` (`_pid_alive` module
        parameter), `api/scheduler.md` (tick also recovers match runs), `api/README.md` (new
        router in the list).
    *   Frontend (Modify): `components/ui.md` (`RemoteBadge`), `App.md` (new route),
        `pages/Jobs.md` and `pages/JobDetail.md` (badge).
    *   Frontend (Create): `lib/matches.md` for file 18, and `pages/Resumes.md` (it has no page
        today; it now also covers the Matches card).
    *   Index pages (Modify). `docs/README.md` says each docs folder has a `README.md` table of
        its files, so the tables that list files this plan adds get new rows:
        *   `docs/README.md`: the code-map tree gains `matching/`.
        *   `docs/code/backend/jobhunt/README.md`: a `matching/` row in the module table.
        *   `docs/code/backend/alembic/README.md`: the revision chain gains
            `d2a4c6e8f0b1_match_runs` after `c9f5a7b1e4d3`.
        *   `docs/code/frontend/README.md`: the routes table gains
            `/resumes/:id/matches/:runId`; the files table gains `lib/matches.ts` and
            `pages/MatchRun.tsx`; the list of endpoints the console calls gains the matching
            endpoints of file 13.

#### 28. `docs/code/backend/jobhunt/api/matches.md` (Create)

*   **Type / Scope**: Code documentation.
*   **Proposed Changes**: The six endpoints of file 13, their parameters, responses and status
    codes.

#### 29. `docs/code/frontend/src/pages/MatchRun.md` (Create)

*   **Type / Scope**: Code documentation.
*   **Proposed Changes**: What the page shows, its filters and URL query.

#### 30. `docs/code/root-files.md` (Modify)

*   **Type / Scope**: Code documentation.
*   **Proposed Changes**:
    *   Add `scoring.yaml` next to `config.yaml`, with what it is for and that each run records
        it.
    *   Environment variables table: `JOBHUNT_SCORING_CONFIG_FILE`, `JOBHUNT_EMBEDDINGS_DB`,
        `JOBHUNT_FASTEMBED_CACHE` (file 2).
    *   Docker section: the backend's new `scoring.yaml` mount and the two new environment
        entries (file 17a).
    *   pyproject section: the new runtime dependencies `fastembed`, `sqlite-vec`, `sqlean.py`,
        `numpy` (file 16).

### Build order

Six phases. Each ends with a check that must pass before the next phase starts, so the app
keeps starting at every step. "A copy of the database" always means one made with
`sqlite3 data/jobhunt.db ".backup /tmp/jobhunt-copy.db"`: the database runs in WAL mode, so a
plain `cp` of `jobhunt.db` alone can miss committed rows.

1.  **Config and storage**: files 1, 2, 3, 4, 10a, 11, 12, 16, 17, 17a.
    Check: `uv sync`; `alembic upgrade head` on a copy of the database (commands in the
    Verification Plan); the backend starts;
    `uv run python -c "from jobhunt.matching.config import load_config; print(load_config().sha256)"`
    prints a hash.
2.  **Scoring modules**: files 5, 6, 7.
    Check, in `uv run python` with the config from `load_config()`. The expected values follow
    from the shipped `scoring.yaml`; if a value in it is changed, the expectation changes with
    it:
    *   `normalize_title("Senior Backend Engineer (Remote)")` returns core
        `"backend engineer"` and level `"senior"`.
    *   `recency_score(0)` and `recency_score(full_days)` are 1.0; `recency_score(half_at_days)`
        is 0.5; `recency_score(half_at_days + 1)` is `old_score`.
    *   `band_score(6, 5, 8)` is 1.0; `band_score(4, 5, 8)` is `1 - under_penalty_per_year`
        (0.75).
    *   `tier(...)` with every score exactly at tier A's bars gives `"A"`; 0.001 below one bar
        gives `"B"` or `"C"`.
    *   `put` the same key twice into a scratch `embeddings.db` without error.
3.  **Running a match from the command line**: files 8, 9, 10.
    Check: create the run through the launcher, which writes the `match_configs` row and the
    `match_runs` row and starts the child: in `uv run python`,
    `with SessionLocal() as s: run = launcher.start(s, 1)` (resume id 1). Watch
    `data/logs/match-<id>.log`; the run ends `ok` with `match_results` rows, and the checks
    of end-to-end step 2 pass. (A run row inserted by hand would fail its foreign key to
    `match_configs`.)
4.  **API**: files 13, 14, 15.
    Check: `curl` each of the six endpoints of file 13 for resume 1 and its run; an unknown
    resume and an unknown run give 404; `new=day` on `/results` gives 400; POST twice while
    the first run is `queued` or `running` → the second is 409.
5.  **Frontend**: files 18–24.
    Check: `npx tsc -b`, `npx oxlint`; the end-to-end steps below.
6.  **Docs**: files 25–30, 27a.
    Check: every page named in files 25–30 and 27a exists, and each new symbol (`scoring.yaml`,
    the four tables, the six endpoints, `RemoteBadge`, the new route) is named on its page.

### Verification Plan

*   **Build**: `cd frontend && npx tsc -b`; `cd backend && uv sync` then
    `uv run python -c "import jobhunt.matching.run"`.
*   **Migration**, on a copy so the real database is untouched:

    ```bash
    sqlite3 data/jobhunt.db ".backup /tmp/jobhunt-copy.db"
    cd backend
    JOBHUNT_DATABASE_URL=sqlite:////tmp/jobhunt-copy.db uv run alembic upgrade head
    JOBHUNT_DATABASE_URL=sqlite:////tmp/jobhunt-copy.db uv run alembic downgrade -1
    JOBHUNT_DATABASE_URL=sqlite:////tmp/jobhunt-copy.db uv run alembic upgrade head
    ```

    Then run the real upgrade on `data/jobhunt.db`.
*   **Unit Tests**: no new tests in this change, by author decision; the existing suite must still
    pass: `cd backend && uv run pytest`.
*   **Static Analysis & Linting**: `cd backend && uv run ruff check . && uv run ruff format
    --check .`; `cd frontend && npx oxlint`.
*   **End to end (manual, in the browser)**:
    1.  Open resume 1, click "Find matching jobs": a run appears as `queued`, then `running` with
        changing stages, then `ok`; counts shown.
    2.  **Results are consistent with the config** (no comparison with the notebook's numbers):
        *   `tier_a + tier_b + tier_c = shortlisted`, and `shortlisted` equals the number of
            `match_results` rows of the run.
        *   Every tier A row meets every tier A bar in the run's stored config
            (`match_configs.body`), every tier B row meets the B bars and not all A bars, and
            every row's `title_score >= shortlist.min_title_score`.
        *   Every score column is in 0–1, and `score` equals the weighted sum of the four scores
            with the config's weights (to 3 decimals).
        *   Every tier A/B row of this first run is tagged new in run and new in day, and
        `match_first_seen` has exactly `tier_a + tier_b` rows for resume 1.
    3.  Click again without changes: reason `manual`, no new `match_configs` row. "New in run"
        lists only jobs not matched by the first run, and `match_first_seen` grew by exactly the
        run's `new_in_run` count. Duration under a minute.
    4.  Change `weights` in `scoring.yaml` to add up to 1.1: the button shows the error and POST
        returns 400. Count `match_runs` rows before and after the click: the count is unchanged
        (CUJ 4: no run is created). Fix it with different valid weights and run: reason `config_change`, a
        second `match_configs` row, the earlier run's page shows "not the current config".
    5.  **Crash recovery.** Stopping the backend is not a crash test: the match process runs in
        its own session (`start_new_session=True`), so Ctrl-C or a reload of the backend does
        not reach it, and the run finishes `ok`. Kill the match process itself instead:
        0.  Set up real embedding work: by now steps 1–4 have embedded every shortlisted job,
            so a new run would have nothing to embed. Stop nothing; move the vector file aside
            with `mv data/embeddings.db /tmp/embeddings-before-step5.db` (the next run
            re-embeds titles, about 1 minute, then requirements, several minutes).
        1.  Start a run and wait until the stage reads `embedding requirements n/N` with `n`
            above 0. Note `N`.
        2.  `kill -9 <pid>`, with the pid from `match_runs.pid`.
        3.  Without restarting the backend, keep the run page open: within 2 seconds it shows
            `failed` / `interrupted`. This shows the dead child is collected and not counted as
            alive (no zombie).
        4.  Restart the backend: the run is still `failed` / `interrupted`, and no new run
            appeared.
        5.  Count the rows of `vec_requirements_bge_small_en_v1_5` in `data/embeddings.db`
            (through `SqliteVecStore`; the `sqlite3` command line cannot read vec0 tables): more
            than 0, because vectors were saved after each batch of 64 before the kill. Start a
            new run: its `embedding requirements n/N` stage shows an `N` smaller than the noted
            one by at least that row count. Afterwards `/tmp/embeddings-before-step5.db` can be
            deleted.
    6.  **Remote.** Tick "Remote only": every row shows the badge, and the page's total equals
        `SELECT count(*) FROM match_results r JOIN jobs j ON j.id = r.job_id WHERE r.run_id = <id>
        AND r.tier IN ('A','B') AND j.workplace_type = 'remote'` (so no remote row is missing
        either). The Jobs page and a remote job's detail page show the badge.
    7.  **Refusals (409).** While a run is `queued` or `running`, click "Find matching jobs"
        again (or POST with `curl`): 409 with the "a match is already running" sentence, and no
        new `match_runs` row. POST for a resume whose status is not `ok`: 409 "Extract the
        resume first", and no new row.
    8.  **New across days** (CUJ 2 and G6), on a copy, so real dates are not changed:
        0.  After steps 1–7, stop the backend and make the copy with
            `sqlite3 data/jobhunt.db ".backup /tmp/jobhunt-copy.db"`. Start the backend with
            `JOBHUNT_DATABASE_URL=sqlite:////tmp/jobhunt-copy.db`; match processes it starts
            inherit the variable and write to the copy too.
        1.  In the copy, move every run and first-seen row of resume 1 back one day:
            `UPDATE match_runs SET match_day = date(match_day, '-1 day') WHERE resume_id = 1`
            and the same for `match_first_seen.first_matched_on`.
        2.  Delete one tier A job's row from `match_first_seen` (call it job X), so it looks
            never matched; note one other tier A job Y that stays.
        3.  Run again. Expect: X is tagged new in run and new in day, and appears in "New today";
            Y is tagged neither and does not appear in "New today"; the "New today" count equals
            `SELECT count(*) FROM match_first_seen WHERE resume_id = 1 AND first_matched_on =
            date('now','localtime')`.
        4.  Run once more the same day. Expect: X is new in day but not new in run; "New today"
            still lists X, with the run from step 8.3 as the one that first matched it.
        5.  Restore: stop the backend and start it again without `JOBHUNT_DATABASE_URL`. The
            real database was never touched; delete `/tmp/jobhunt-copy.db`.

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

*Drafted with EGM*
