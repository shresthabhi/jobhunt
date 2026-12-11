"""Shared, content-addressed store for files linked from job postings (mostly PDFs).

Many sites link the same documents from every posting (Cognizant: a privacy statement and a
notice PDF on all ~1,800 jobs; Jio: 5 PDFs on ~1,200 jobs). Each distinct file is kept once:

    data/attachments/{sha[:2]}/{sha256}{ext}

and a job links to it through its `attachments` list (jobs.attachments and job.json):

    {"url": <source url>, "name": "TSPN_english.pdf", "file": "attachments/ab/ab12...pdf",
     "sha256": "ab12...", "size": 81234}

A failed download is recorded as {"url", "file": None, "error"} and never fails the job.

Within one process a URL fetched in the last `detail_cache_hours` (config.yaml, default 72) is not
downloaded again: the stored file is linked instead. Freshness of these documents doesn't matter
(see docs/cache-and-storage.md), so a privacy PDF changing on the site within that window is fine.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import time
import uuid
from pathlib import Path

from jobhunt.settings import get_settings, load_user_config

STORE_DIR = "attachments"  # under data_dir
_MEMO: dict[str, tuple[float, dict]] = {}  # url -> (monotonic time stored, entry)


def store_root() -> Path:
    return get_settings().data_dir / STORE_DIR


def safe_name(url: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]", "_", url.split("?")[0].rstrip("/").rsplit("/", 1)[-1])
    return name[:120] or "attachment"


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def store_file(src: Path, name: str, *, move: bool = True) -> dict:
    """Put `src` into the shared store (once per content) and return the link fields.

    The file is moved (or copied when move=False); if the same content is already stored, `src`
    is just removed (move=True) or left alone (move=False).
    """
    sha = file_sha256(src)
    ext = Path(name).suffix.lower()[:10]
    dest = store_root() / sha[:2] / f"{sha}{ext}"
    if dest.exists():
        if move:
            src.unlink()
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{uuid.uuid4().hex}.part")
        (shutil.move if move else shutil.copyfile)(src, tmp)
        tmp.replace(dest)  # atomic: a reader never sees a half-written file
    return {
        "name": name,
        "file": str(dest.relative_to(get_settings().data_dir)),
        "sha256": sha,
        "size": dest.stat().st_size,
    }


def _memo_seconds() -> float:
    hours = (load_user_config().get("crawl") or {}).get("detail_cache_hours", 72)
    return float(hours) * 3600


async def fetch(client, url: str) -> dict:
    """Download `url` once into the shared store; returns the job's attachment entry."""
    hit = _MEMO.get(url)
    fresh = hit and time.monotonic() - hit[0] < _memo_seconds()
    if fresh and (get_settings().data_dir / hit[1]["file"]).is_file():
        return dict(hit[1])
    tmp_dir = store_root() / ".incoming" / uuid.uuid4().hex
    try:
        path = await client.download(url, tmp_dir)
        entry = {"url": url, **store_file(path, path.name)}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    _MEMO[url] = (time.monotonic(), entry)
    return dict(entry)


def resolve(attachments: list | None, name: str) -> Path | None:
    """The stored file a job lists under `name` (its original file name), if any."""
    for a in attachments or []:
        if a.get("file") and a.get("name") == name:
            path = get_settings().data_dir / a["file"]
            if path.is_file():
                return path
    return None
