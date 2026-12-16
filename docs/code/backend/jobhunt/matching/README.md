# `backend/jobhunt/matching/`: job matching

Scores every active job against one resume, without an LLM, and stores the result as a **match run**. The numbers the scoring uses (weights, tier bars, word lists, the skill dictionary, patterns) all live in the hand-edited file [`scoring.yaml`](../../../../../scoring.yaml) at the repository root. The reviewed design is [docs/designs/job-matching.md](../../../../designs/job-matching.md); where the two differ, these pages describe the code.

For the whole scoring flow as one diagram with the real numbers, and a worked example, see [How a job is scored](../../../../scoring-flow.md).

A run is started from the resume page through `POST /resumes/{id}/matches` ([api/matches.py](../api/matches.md)). The API writes a `match_runs` row with status `queued` and starts `python -m jobhunt.matching --run <id>` as a separate child process ([launcher.py](launcher.md)). The child does the work ([run.py](run.md)) and the page polls `GET /matches/{run_id}` to show progress ([frontend: MatchRun page](../../../frontend/src/pages/MatchRun.md), [frontend: lib/matches](../../../frontend/src/lib/matches.md)).

The API process never imports [vectors.py](vectors.md), so the embedding model (fastembed and onnxruntime) is loaded only in the child.

## Files

| File | Summary |
|---|---|
| [\_\_init\_\_.py](__init__.md) | Package marker with a docstring pointing to these pages. |
| [\_\_main\_\_.py](__main__.md) | `python -m jobhunt.matching --run <id>`: runs one queued run; sets the exit code; turns SIGTERM into a "failed" run. |
| [config.py](config.md) | Reads and checks `scoring.yaml`; any problem is a `ConfigError` naming the key. Hashes the checked config so each run records exactly which numbers it used. |
| [text.py](text.md) | Text rules: normalise a job title, cut out the requirements section, find dictionary skills, read "3-5 years of experience" from a description. |
| [vectors.py](vectors.md) | The two interfaces `Embedder` and `VectorStore`, the fastembed model, and the sqlite-vec store in `data/embeddings.db`. |
| [scores.py](scores.md) | Pure scoring functions: title, requirements, recency, experience, tier, weighted score. No database, no files. |
| [run.py](run.md) | One run from start to finish (steps 0 to 9 below), in the child process. |
| [launcher.py](launcher.md) | Starts runs as child processes (one at a time), and marks runs whose process died as failed. |

## What a run does

Each step sets `match_runs.stage` (the progress text the page shows) and commits. Details are in [run.py](run.md).

| Step | Stage text | What happens |
|---|---|---|
| 0 | `starting` | Claim the run: if it is not `queued`, leave it alone and exit; else set `running`. |
| 1 | `loading resume` | Load the resume (`parsed`, `computed`) and the config stored for the run (not the file as it is now). Work out the resume's titles, skills with evidence weights, and years of experience. A resume with no titles to match fails the run. |
| 2 | `loading jobs`, `embedding titles n/N`, `scoring titles` | Load every active job (no description), normalise each title to a core title and a level word, embed the distinct cores that are not stored yet, and score each core against the resume's titles. |
| 3 | `shortlisting` | Keep jobs whose title score is at least `shortlist.min_title_score`. Only these are scored further and stored. |
| 4 | `loading descriptions`, `embedding requirements n/N`, `scoring requirements` | For the shortlist: load descriptions, cut out the requirements text, find skills (keyword score), embed the text and compare it with the resume's experience entries (embedding score), blend the two. |
| 5 | `scoring recency` | Age in days from the job's `sort_date` to the run's `match_day`; newer scores higher. |
| 6 | `experience` | Find each job's years band (stated, from the description, from the title's level word, or from similar titles) and compare it with the resume's years. |
| 7 | `tiering` | Round the four scores to 3 decimals, give tier A, B or C, and compute the weighted score. |
| 8 | `new tags` | Compare with `match_first_seen` to mark jobs first matched in this run or on this day. |
| 9 | `saving` | In one transaction: insert `match_results`, insert the new `match_first_seen` rows, set the counts and status `ok`. |

Any error or stop in steps 1 to 9 marks the run `failed` with the error text. Results are written only at step 9, so a failed run leaves no partial results. Vectors embedded before the failure are already saved in `data/embeddings.db`, so the next run does not embed them again.

**Measured time** (laptop CPU, 55,467 active jobs, about 2,300 shortlisted): the first run with an empty `data/embeddings.db` took about 3.5 minutes (26,425 distinct titles and about 1,500 requirement texts embedded); later runs take about 6 seconds.

## The two vector interfaces

Scoring code depends only on two `Protocol` classes in [vectors.py](vectors.md):

- **`Embedder`**: `model_name`, `dim`, and `embed(texts)`, which returns a float32 array with one unit-length row per text. Today: `FastEmbedEmbedder` (fastembed, model `BAAI/bge-small-en-v1.5` from `scoring.yaml`).
- **`VectorStore`**: keeps vectors by `kind` (`title` or `requirements`) and key.
  - `get(kind, keys)`: the stored vectors for the keys it has.
  - `put(kind, items)`: store vectors.
  - `get_or_embed(kind, items, embedder, progress=None)`: get what is stored, embed and store the rest, return every row in key order.
  - `all(kind)`: every stored key and vector of a kind.
  - `nearest(kind, vector, k, allowed_keys=None)`: the `k` closest stored vectors as `(key, cosine)`.

  Today: `SqliteVecStore`, one sqlite-vec `vec0` table per kind and model in `data/embeddings.db`. The run calls only `get_or_embed`, which is built on `get` and `put`. Nothing in the code calls `all` or `nearest` today; they are part of the interface so that a later store offers the same calls (for example, switching the title step to `nearest` if there are too many titles to compare in memory).

### Adding another store or model

1. Write a class with the five `VectorStore` methods (or `model_name`, `dim` and `embed` for an `Embedder`). For `get_or_embed`, the module-level function `vectors.get_or_embed(store, ...)` already implements it on top of `get` and `put`, so a new store can call it, as `SqliteVecStore` does.
2. Add a branch in `make_store(cfg, embedder)` (or `make_embedder(cfg)`) in [vectors.py](vectors.md) that returns the new class, for example chosen by a new key in `scoring.yaml` or a new setting. These two functions are the only places that name the concrete classes; [run.py](run.md) calls them and nothing else changes.
3. If the choice comes from `scoring.yaml`, add the key to the pydantic models in [config.py](config.md): unknown keys are rejected.

## Where it fits

- **Called by:** [api/matches.py](../api/matches.md) (`launcher.start`, `active_run`, `check`; `config.load_config`), [main.py](../main.md) (`launcher.recover` at start-up), [api/scheduler.py](../api/scheduler.md) (`launcher.recover` every minute when auto-resume is on).
- **Depends on:** [checkpoint.py](../checkpoint.md) (`_pid_alive`), [db.py](../db.md), [models.py](../models.md), [settings.py](../settings.md) (`scoring_config_file`, `embeddings_db`, `fastembed_cache`, `data_dir`), [util.py](../util.md).
- **DB tables:** `match_configs`, `match_runs`, `match_results`, `match_first_seen` (written); `resume_profiles`, `jobs` (read).
- **Files:** `scoring.yaml` (read), `data/embeddings.db` (vectors, safe to delete), `data/logs/match-<id>.log` (the child's output), the fastembed model cache (default `~/.cache/fastembed`).
