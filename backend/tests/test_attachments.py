"""Attachments are stored once per distinct file and linked from every job that lists them."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from jobhunt import attachments, scrape
from jobhunt.db import SessionLocal
from jobhunt.models import Company
from jobhunt.models import Job as JobRow
from jobhunt.settings import get_settings
from jobhunt.tools import dedupe_attachments
from jobhunt.util import utcnow

PRIVACY = b"%PDF-1.4 same privacy statement on every job"
JD = b"%PDF-1.4 a real job description"


class FakeDownloads:
    """PoliteClient.download stand-in: writes known bytes per URL and counts the requests."""

    def __init__(self, files: dict[str, bytes]):
        self.files = files
        self.calls: list[str] = []

    async def download(self, url: str, dest_dir: Path) -> Path:
        self.calls.append(url)
        if url not in self.files:
            raise RuntimeError("HTTP 404")
        dest_dir.mkdir(parents=True, exist_ok=True)
        path = dest_dir / attachments.safe_name(url)
        path.write_bytes(self.files[url])
        return path


def _job(job_id: str, urls: list[str]):
    return SimpleNamespace(job_id=job_id), SimpleNamespace(attachments=urls)


def test_each_file_is_downloaded_and_stored_once():
    attachments._MEMO.clear()
    a, b, c = (
        "https://x.example/docs/privacy.pdf",
        "https://y.example/legal/privacy-copy.pdf",  # other URL, same bytes
        "https://x.example/jd/123.pdf",
    )
    client = FakeDownloads({a: PRIVACY, b: PRIVACY, c: JD})
    pairs = [
        _job("1", [a, c]),
        _job("2", [a]),
        _job("3", [b]),
        _job("4", ["https://x.example/gone.pdf"]),
    ]
    jobs, raws = zip(*pairs, strict=True)
    out = asyncio.run(scrape._download_attachments(client, None, list(jobs), list(raws)))

    assert client.calls.count(a) == 1  # job 2 reused job 1's download
    first, jd = out["1"]
    assert out["2"][0]["file"] == first["file"]
    assert out["3"][0]["file"] == first["file"]  # same content from another URL: one copy
    assert out["3"][0]["name"] == "privacy-copy.pdf" and out["3"][0]["url"] == b
    assert jd["file"] != first["file"]
    data_dir = get_settings().data_dir
    assert (data_dir / first["file"]).read_bytes() == PRIVACY
    assert first["file"].startswith("attachments/") and first["file"].endswith(".pdf")
    assert out["4"][0]["file"] is None and "HTTP 404" in out["4"][0]["error"]
    assert not list((attachments.store_root() / ".incoming").glob("*"))  # temp dirs cleaned


def _job_row(name: str, slug: str, job_id: str, entries: list) -> int:
    with SessionLocal() as s:
        c = s.scalar(select(Company).where(Company.name == name))
        if c is None:
            c = Company(name=name, slug=slug)
            s.add(c)
            s.flush()
        s.execute(delete(JobRow).where(JobRow.company_name == name, JobRow.job_id == job_id))
        files_dir = f"jobs/{slug}/{job_id}"
        row = JobRow(
            company_id=c.id,
            company_name=name,
            job_id=job_id,
            first_seen_at=utcnow(),
            last_seen_at=utcnow(),
            is_active=True,
            files_dir=files_dir,
            attachments=entries,
        )
        s.add(row)
        s.commit()
        folder = get_settings().data_dir / files_dir
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "job.json").write_text(json.dumps({"job_id": job_id, "attachments": entries}))
        return row.id


def test_job_page_lists_and_serves_linked_files():
    from jobhunt.main import app

    src = get_settings().data_dir / "tmp-src" / "privacy.pdf"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(PRIVACY)
    entry = {"url": "https://x.example/privacy.pdf", **attachments.store_file(src, src.name)}
    pk = _job_row("Linked Co", "linked-co", "J1", [entry])

    api = TestClient(app)
    files = {f["name"]: f["size"] for f in api.get(f"/jobs/{pk}").json()["files"]}
    assert files["attachments/privacy.pdf"] == len(PRIVACY)
    r = api.get(f"/jobs/{pk}/files/attachments/privacy.pdf")
    assert r.status_code == 200 and r.content == PRIVACY
    assert api.get(f"/jobs/{pk}/files/attachments/other.pdf").status_code == 404


def test_dedupe_tool_moves_copies_to_the_store_and_relinks_jobs():
    data_dir = get_settings().data_dir
    entries = {}
    for job_id in ("D1", "D2"):
        rel = f"jobs/dedupe-co/{job_id}/attachments/privacy.pdf"
        (data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (data_dir / rel).write_bytes(PRIVACY)
        entries[job_id] = [{"url": "https://x.example/privacy.pdf", "file": rel}]
    ids = {j: _job_row("Dedupe Co", "dedupe-co", j, e) for j, e in entries.items()}
    db = Path(get_settings().database_url.removeprefix("sqlite:///"))

    assert dedupe_attachments.main(["--db", str(db)]) == 0  # dry run changes nothing
    assert (data_dir / entries["D1"][0]["file"]).exists()

    assert dedupe_attachments.main(["--db", str(db), "--apply"]) == 0
    con = sqlite3.connect(db)
    links = {
        pk: json.loads(con.execute("SELECT attachments FROM jobs WHERE id=?", (pk,)).fetchone()[0])
        for pk in ids.values()
    }
    con.close()
    (d1,), (d2,) = links[ids["D1"]], links[ids["D2"]]
    assert d1["file"] == d2["file"] and d1["file"].startswith("attachments/")
    assert d1["name"] == "privacy.pdf" and d1["url"] == "https://x.example/privacy.pdf"
    assert (data_dir / d1["file"]).read_bytes() == PRIVACY
    assert not (data_dir / "jobs/dedupe-co/D1/attachments").exists()  # copy + empty dir gone
    doc = json.loads((data_dir / "jobs/dedupe-co/D2/job.json").read_text())
    assert doc["attachments"][0]["file"] == d1["file"]

    assert dedupe_attachments.main(["--db", str(db), "--apply"]) == 0  # re-run: nothing to do
