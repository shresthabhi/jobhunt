# `backend/jobhunt/matching/vectors.py`

**Source:** [vectors.py](../../../../../backend/jobhunt/matching/vectors.py)
**In one sentence:** Defines what scoring needs from an embedding model (`Embedder`) and a vector store (`VectorStore`), with today's implementations: the fastembed model and a sqlite-vec store in `data/embeddings.db`.

## What it does

An **embedding** is a list of numbers (here 384) that represents the meaning of a text, so that two texts with similar meaning get vectors pointing in similar directions. The **cosine** of the angle between two unit-length vectors (their dot product) measures that similarity.

Embedding is the slow part of a run, so vectors are stored and reused. Two kinds are stored:

| `kind` | key | text embedded |
|---|---|---|
| `title` | the normalised core title (from [text.py](text.md)) | the same core title |
| `requirements` | SHA-256 of the exact text embedded | a job's requirements text, cut to `embedding.requirements_max_chars` |

Because a key is the text itself (or a hash of it), and vectors are stored per model, a stored key never needs a different vector. An edited posting, or a config edit that changes which text is cut out, gives a new key. Two jobs with identical requirements text share one vector.

Scoring code depends only on the two `Protocol` classes. `make_embedder` and `make_store` are the only places that name the concrete classes, so another vector database is one new class and one branch there (see the [folder README](README.md#adding-another-store-or-model)).

## Where it fits

- **Called by:** [run.py](run.md) only (`make_embedder`, `make_store`, `Embedder.embed`, `VectorStore.get_or_embed`). The API process never imports this module, so it never loads fastembed or onnxruntime.
- **Depends on:** [config.py](config.md) (`ScoringConfig`: `embedding.model`), [settings.py](../settings.md) (`embeddings_db`, `fastembed_cache`), numpy, `fastembed`, `sqlean` (a `sqlite3`-compatible module with its own SQLite build that can load extensions), `sqlite_vec`.
- **DB tables:** none in `jobhunt.db`. In `data/embeddings.db`: one `vec0` table per kind and model, for example `vec_title_bge_small_en_v1_5` and `vec_requirements_bge_small_en_v1_5`.
- **Files:** `data/embeddings.db` (read/write); the model files in the fastembed cache (default `~/.cache/fastembed`, about 64 MB, downloaded on first use).

## Functions and classes

### Constants and types
- `EMBED_BATCH = 64`: texts embedded (and stored) per batch.
- `GET_CHUNK = 500`: keys per `SELECT ... IN (...)` or `DELETE`.
- `Progress`: a callback `(done, total) -> None`.

### `class Embedder(Protocol)`
- `model_name: str`, `dim: int`.
- `embed(texts) -> np.ndarray`: float32 array of shape `(len(texts), dim)`, each row unit length.

### `class VectorStore(Protocol)`
- `get(kind, keys) -> {key: vector}`: only the keys it has.
- `put(kind, items)`: store `{key: vector}`.
- `get_or_embed(kind, items, embedder, progress=None) -> np.ndarray`: `items` is `{key: text}`; returns one row per key, in the order of `items`.
- `all(kind) -> (keys, array)`: every stored vector of a kind.
- `nearest(kind, vector, k, allowed_keys=None) -> [(key, cosine)]`: the `k` closest, closest first.

### `_unit(vectors) -> np.ndarray`
- Scales each row to length 1 (a zero row is left as zeros); accepts one vector or a matrix; returns float32.

### `get_or_embed(store, kind, items, embedder, progress=None) -> np.ndarray`
- **What it does:** the shared body of `VectorStore.get_or_embed`. Reads the stored vectors with `store.get`, embeds the missing texts in batches of 64, and calls `store.put` after **each** batch, so work done before a crash or stop is kept.
- **Progress:** `progress(done, total)` counts only the texts embedded now (not all keys). With nothing to embed it is called once as `(0, 0)`, so the stage still reads, for example, `embedding requirements 0/0`.
- **Returns:** all rows in key order; an empty `(0, dim)` array for no keys.

### `class FastEmbedEmbedder(model_name, cache_dir=None)`
- **What it does:** wraps `fastembed.TextEmbedding`, which runs an ONNX model on the CPU.
- **Constructor:** checks the model is in fastembed's supported list (else `ValueError: embedding model not supported by fastembed: ...`) and reads its `dim`. The model itself is loaded on the first `embed` call, with `cache_dir` (default `settings.fastembed_cache`).
- `embed(texts)`: unit-length float32 rows; an empty input gives a `(0, dim)` array.

### `model_slug(model_name) -> str`
- The part after the last `/`, lower-cased, every non-letter-or-digit replaced by `_`: `BAAI/bge-small-en-v1.5` → `bge_small_en_v1_5`. Used in table names.

### `class SqliteVecStore(path, model_name, dim)`
- **Opening:** creates the parent folder, connects with `sqlean` (30 s timeout, autocommit), loads the sqlite-vec extension, then turns extension loading off again, and sets WAL journal mode. The local Python build (pyenv 3.12.8, per the design) has no `enable_load_extension` in its `sqlite3`, which is why `sqlean` is used here; the main database still uses the standard `sqlite3` through SQLAlchemy.
- `_table(kind)`: `kind` must be lower-case letters only (it becomes part of a table name). Creates, on first use, `vec_<kind>_<model slug>` as a `vec0` virtual table with `key TEXT PRIMARY KEY` and `embedding float[<dim>] distance_metric=cosine`.
- `get(kind, keys)`: reads by key, 500 keys per query, duplicates ignored.
- `put(kind, items)`: re-normalises each vector, then in one `BEGIN IMMEDIATE` transaction deletes the batch's keys and inserts them (vec0 has no `INSERT OR REPLACE`). The delete only matters when the same key is embedded twice, for example by a notebook and a run at the same time; in normal use `get_or_embed` puts only keys `get` did not return. Any error rolls the batch back.
- `get_or_embed(...)`: calls the module function above.
- `all(kind)`: every key and vector of the kind.
- `nearest(kind, vector, k, allowed_keys=None)`: without `allowed_keys`, a vec0 `MATCH ... AND k = ?` query, cosine = 1 − distance. With `allowed_keys`, exact cosines in numpy over `get(kind, allowed_keys)` (vec0 cannot filter a `MATCH` by a list of keys).
- `close()`: closes the connection.

### `make_embedder(cfg) -> Embedder`, `make_store(cfg, embedder) -> VectorStore`
- Return `FastEmbedEmbedder(cfg.embedding.model)` and `SqliteVecStore(settings.embeddings_db, embedder.model_name, embedder.dim)`. The only places that name the concrete classes.

## Gotchas and limits

- **Nothing is ever deleted** in normal use. Vectors of closed or edited jobs stay in `embeddings.db` (about 1.5 KB each). The file can be deleted at any time; the next run embeds everything again (about 3.5 minutes for today's data instead of about 6 seconds).
- Changing `embedding.model` in `scoring.yaml` creates new tables for the new model; vectors of two models are never mixed. The old tables stay.
- [run.py](run.md) does not call `close()`; the connection closes when the child process exits.
- `all` and `nearest` are not called by any code today.
