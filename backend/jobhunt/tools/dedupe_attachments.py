"""Move per-job attachment copies into the shared store and delete the duplicates.

Before: every job kept its own copy under data/jobs/{slug}/{job_dir}/attachments/ (Jio: the same
5 PDFs ~1,229 times each). After: one copy per distinct file in data/attachments/ (see
jobhunt.attachments) and each job's `attachments` entries (jobs table and job.json) point to it.

Every database that points into this data folder must be passed in the same run (for example
the real database and a sandbox copy): the old copies are deleted at the end, after which a
database left out still points at files that are gone. The old->new mapping is also written
to data/attachments/legacy_map.json, and later runs read it, so such a database can still be
fixed with a second run.

Dry run by default; --apply makes the changes. Safe to re-run: entries already pointing at the
store are left alone.

    uv run python -m jobhunt.tools.dedupe_attachments --db ../data/jobhunt.db [--db ...] [--apply]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path

from jobhunt import attachments
from jobhunt.settings import get_settings


def _scan(data_dir: Path) -> list[Path]:
    return sorted(p for p in (data_dir / "jobs").glob("*/*/attachments/*") if p.is_file())


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _relink(entries: list, mapping: dict[str, dict]) -> tuple[list, int, int]:
    """Entries with old per-job paths rewritten to the store; (entries, changed, missing)."""
    out, changed, missing = [], 0, 0
    for e in entries:
        old = e.get("file")
        if old and old.startswith("jobs/"):
            if old in mapping:
                e = {"url": e.get("url"), **mapping[old]}
                changed += 1
            else:
                missing += 1  # file already gone from disk and not in the saved mapping
        out.append(e)
    return out, changed, missing


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", action="append", required=True, type=Path, help="SQLite file")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    args = ap.parse_args(argv)

    data_dir = get_settings().data_dir
    map_path = attachments.store_root() / "legacy_map.json"
    mapping: dict[str, dict] = json.loads(map_path.read_text()) if map_path.exists() else {}

    files = _scan(data_dir)
    total = sum(p.stat().st_size for p in files)
    shas: dict[str, int] = {}
    for p in files:
        rel = str(p.relative_to(data_dir))
        if args.apply:
            mapping[rel] = attachments.store_file(p, p.name, move=False)
        else:
            sha = attachments.file_sha256(p)
            shas[sha] = p.stat().st_size
            mapping[rel] = {"name": p.name, "file": f"attachments/{sha[:2]}/{sha}", "sha256": sha}
    if args.apply:
        shas = {m["sha256"]: m["size"] for m in mapping.values()}
    kept = sum(shas.values())
    print(f"per-job copies: {len(files):,} files, {_human(total)}")
    print(f"distinct files: {len(shas):,}, {_human(kept)} -> frees about {_human(total - kept)}")
    by_company = Counter(p.parts[-4] for p in files)
    print("most copies:", ", ".join(f"{c} {n:,}" for c, n in by_company.most_common(5)))

    for db in args.db:
        con = sqlite3.connect(db)
        rows = con.execute(
            "SELECT id, attachments, files_dir FROM jobs WHERE attachments IS NOT NULL"
        ).fetchall()
        changed_rows = changed = missing = 0
        for job_id, raw, files_dir in rows:
            entries, n, m = _relink(json.loads(raw) or [], mapping)
            missing += m
            if not n:
                continue
            changed += n
            changed_rows += 1
            if args.apply:
                con.execute(
                    "UPDATE jobs SET attachments = ? WHERE id = ?", (json.dumps(entries), job_id)
                )
                doc_path = data_dir / files_dir / "job.json" if files_dir else None
                if doc_path is not None and doc_path.exists():
                    doc = json.loads(doc_path.read_text())
                    doc["attachments"] = entries
                    doc_path.write_text(json.dumps(doc, indent=1, ensure_ascii=False))
        if args.apply:
            con.commit()
        con.close()
        print(
            f"{db}: {changed:,} links in {changed_rows:,} jobs"
            f"{' rewritten' if args.apply else ' to rewrite'}"
            + (f"; {missing:,} point at files no longer on disk (left as is)" if missing else "")
        )

    if not args.apply:
        print("dry run: nothing changed (add --apply)")
        return 0
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(mapping, indent=0))
    for p in files:
        p.unlink()
        if not any(p.parent.iterdir()):
            p.parent.rmdir()
    print(f"deleted {len(files):,} per-job copies; mapping saved to {map_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
