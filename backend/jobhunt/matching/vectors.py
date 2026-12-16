"""The vector seam: what scoring needs from an embedding model and a vector store.

Scoring code depends only on the `Embedder` and `VectorStore` protocols. `make_embedder` and
`make_store` are the only places that name the concrete classes, so a later vector database
is one new class and one branch there.

`kind` is `title` (key: the normalised core title) or `requirements` (key: SHA-256 of the
exact embedded text). Vectors are stored per model, so a key never needs a different vector;
`put` deletes before inserting only as a guard (vec0 has no INSERT OR REPLACE).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

import numpy as np

from jobhunt.matching.config import ScoringConfig
from jobhunt.settings import get_settings

Progress = Callable[[int, int], None]  # (done, total)
EMBED_BATCH = 64
GET_CHUNK = 500


class Embedder(Protocol):
    model_name: str
    dim: int

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """float32 array (n, dim), each row unit length."""
        ...


class VectorStore(Protocol):
    def get(self, kind: str, keys: Sequence[str]) -> dict[str, np.ndarray]: ...

    def put(self, kind: str, items: dict[str, np.ndarray]) -> None: ...

    def get_or_embed(
        self,
        kind: str,
        items: dict[str, str],
        embedder: Embedder,
        progress: Progress | None = None,
    ) -> np.ndarray: ...

    def all(self, kind: str) -> tuple[list[str], np.ndarray]: ...

    def nearest(
        self,
        kind: str,
        vector: np.ndarray,
        k: int,
        allowed_keys: Sequence[str] | None = None,
    ) -> list[tuple[str, float]]: ...


def _unit(vectors: np.ndarray) -> np.ndarray:
    v = np.asarray(vectors, dtype=np.float32)
    if v.ndim == 1:
        v = v[None, :]
    norms = np.linalg.norm(v, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (v / norms).astype(np.float32)


def get_or_embed(
    store: VectorStore,
    kind: str,
    items: dict[str, str],
    embedder: Embedder,
    progress: Progress | None = None,
) -> np.ndarray:
    """Shared body of `VectorStore.get_or_embed`: get what is stored, embed the rest in
    batches (storing each batch, so work done before a crash is kept), return all rows in
    the order of `items`. `progress(done, total)` counts only the texts embedded now; with
    nothing to embed it is called once as (0, 0)."""
    keys = list(items)
    found = store.get(kind, keys)
    missing = [k for k in keys if k not in found]
    total = len(missing)
    if progress is not None and total == 0:
        progress(0, 0)
    for start in range(0, total, EMBED_BATCH):
        batch = missing[start : start + EMBED_BATCH]
        vecs = embedder.embed([items[k] for k in batch])
        new = dict(zip(batch, vecs, strict=True))
        store.put(kind, new)
        found.update(new)
        if progress is not None:
            progress(min(start + EMBED_BATCH, total), total)
    if not keys:
        return np.zeros((0, embedder.dim), dtype=np.float32)
    return np.stack([found[k] for k in keys]).astype(np.float32)


# --- concrete classes ---------------------------------------------------------------------
class FastEmbedEmbedder:
    """fastembed's ONNX model, loaded on first use (so importing this costs nothing)."""

    def __init__(self, model_name: str, cache_dir: Path | None = None):
        from fastembed import TextEmbedding

        info = next(
            (m for m in TextEmbedding.list_supported_models() if m["model"] == model_name), None
        )
        if info is None:
            raise ValueError(f"embedding model not supported by fastembed: {model_name}")
        self.model_name = model_name
        self.dim = int(info["dim"])
        self._cache_dir = cache_dir or get_settings().fastembed_cache
        self._model = None

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(self.model_name, cache_dir=str(self._cache_dir))
        return _unit(np.array(list(self._model.embed(list(texts))), dtype=np.float32))


def model_slug(model_name: str) -> str:
    """'BAAI/bge-small-en-v1.5' -> 'bge_small_en_v1_5'."""
    return re.sub(r"[^a-z0-9]", "_", model_name.rsplit("/", 1)[-1].lower())


class SqliteVecStore:
    """vec0 tables in one SQLite file (`data/embeddings.db`), one table per kind and model."""

    def __init__(self, path: Path, model_name: str, dim: int):
        import sqlean
        import sqlite_vec

        path.parent.mkdir(parents=True, exist_ok=True)
        self.dim = dim
        self._slug = model_slug(model_name)
        self._conn = sqlean.connect(str(path), timeout=30, isolation_level=None)
        self._conn.enable_load_extension(True)
        sqlite_vec.load(self._conn)
        self._conn.enable_load_extension(False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._ready: set[str] = set()

    def close(self) -> None:
        self._conn.close()

    def _table(self, kind: str) -> str:
        if not re.fullmatch(r"[a-z]+", kind):
            raise ValueError(f"bad vector kind: {kind!r}")
        table = f"vec_{kind}_{self._slug}"
        if table not in self._ready:
            self._conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS {table} USING vec0("
                f"key TEXT PRIMARY KEY, embedding float[{self.dim}] distance_metric=cosine)"
            )
            self._ready.add(table)
        return table

    def get(self, kind: str, keys: Sequence[str]) -> dict[str, np.ndarray]:
        table = self._table(kind)
        out: dict[str, np.ndarray] = {}
        unique = list(dict.fromkeys(keys))
        for start in range(0, len(unique), GET_CHUNK):
            chunk = unique[start : start + GET_CHUNK]
            marks = ",".join("?" * len(chunk))
            for key, blob in self._conn.execute(
                f"SELECT key, embedding FROM {table} WHERE key IN ({marks})", chunk
            ):
                out[key] = np.frombuffer(blob, dtype=np.float32).copy()
        return out

    def put(self, kind: str, items: dict[str, np.ndarray]) -> None:
        if not items:
            return
        table = self._table(kind)
        keys = list(items)
        rows = [(k, _unit(items[k])[0].tobytes()) for k in keys]
        cur = self._conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            for start in range(0, len(keys), GET_CHUNK):
                chunk = keys[start : start + GET_CHUNK]
                cur.execute(
                    f"DELETE FROM {table} WHERE key IN ({','.join('?' * len(chunk))})", chunk
                )
            cur.executemany(f"INSERT INTO {table}(key, embedding) VALUES (?, ?)", rows)
            cur.execute("COMMIT")
        except BaseException:
            cur.execute("ROLLBACK")
            raise

    def get_or_embed(
        self,
        kind: str,
        items: dict[str, str],
        embedder: Embedder,
        progress: Progress | None = None,
    ) -> np.ndarray:
        return get_or_embed(self, kind, items, embedder, progress)

    def all(self, kind: str) -> tuple[list[str], np.ndarray]:
        table = self._table(kind)
        keys: list[str] = []
        vecs: list[np.ndarray] = []
        for key, blob in self._conn.execute(f"SELECT key, embedding FROM {table}"):
            keys.append(key)
            vecs.append(np.frombuffer(blob, dtype=np.float32))
        if not keys:
            return [], np.zeros((0, self.dim), dtype=np.float32)
        return keys, np.stack(vecs).astype(np.float32)

    def nearest(
        self,
        kind: str,
        vector: np.ndarray,
        k: int,
        allowed_keys: Sequence[str] | None = None,
    ) -> list[tuple[str, float]]:
        """The k closest stored vectors as (key, cosine), closest first."""
        query = _unit(vector)[0]
        if allowed_keys is not None:
            # vec0 filters a MATCH only on its own metadata columns, so do this one in numpy.
            found = self.get(kind, allowed_keys)
            if not found:
                return []
            keys = list(found)
            cos = np.stack([found[x] for x in keys]) @ query
            order = np.argsort(-cos, kind="stable")[:k]
            return [(keys[i], float(cos[i])) for i in order]
        table = self._table(kind)
        rows = self._conn.execute(
            f"SELECT key, distance FROM {table} WHERE embedding MATCH ? AND k = ? "
            "ORDER BY distance",
            (query.tobytes(), int(k)),
        ).fetchall()
        return [(key, 1.0 - float(dist)) for key, dist in rows]


# --- the only places that name the concrete classes ---------------------------------------
def make_embedder(cfg: ScoringConfig) -> Embedder:
    return FastEmbedEmbedder(cfg.embedding.model)


def make_store(cfg: ScoringConfig, embedder: Embedder) -> VectorStore:
    return SqliteVecStore(get_settings().embeddings_db, embedder.model_name, embedder.dim)
