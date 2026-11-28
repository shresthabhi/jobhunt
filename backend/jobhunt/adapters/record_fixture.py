"""Record a live adapter run as a test fixture:

    uv run python -m jobhunt.adapters.record_fixture <adapter_name> "<Company name>"
    uv run python -m jobhunt.adapters.record_fixture <adapter_name> --replay   # after parser changes

Writes tests/fixtures/<adapter_name>/ (responses) and expected.json (company + job count).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import select

from jobhunt.adapters.base import finalize_job
from jobhunt.adapters.registry import adapter_by_name
from jobhunt.adapters.runner import company_ref
from jobhunt.crawl.polite import PoliteClient
from jobhunt.crawl.recording import RecordingClient
from jobhunt.db import SessionLocal
from jobhunt.models import Company

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"


async def replay(adapter_name: str) -> None:
    """Rebuild expected.json from already-recorded responses (after a parser change)."""
    from jobhunt.adapters.base import CompanyRef
    from jobhunt.crawl.recording import ReplayClient

    out = FIXTURES / adapter_name
    exp = json.loads((out / "expected.json").read_text())
    ref = CompanyRef(**exp["company"])
    adapter = adapter_by_name(adapter_name)
    client = ReplayClient(out)
    jobs = [finalize_job(adapter.normalize(r, ref)) for r in await adapter.fetch_jobs(ref, client)]
    if client.missed:
        sys.exit(f"fixture incomplete, re-record live: {client.missed[:3]}")
    exp.update(job_count=len(jobs), first_job=jobs[0].model_dump(mode="json") if jobs else None)
    (out / "expected.json").write_text(json.dumps(exp, indent=1))
    print(f"rebuilt expected.json for {adapter_name} ({len(jobs)} jobs)")


async def main(adapter_name: str, company_name: str) -> None:
    with SessionLocal() as s:
        c = s.scalar(select(Company).where(Company.name == company_name))
    if c is None:
        sys.exit(f"no company named {company_name!r}")
    ref = company_ref(c)
    adapter = adapter_by_name(adapter_name)
    out = FIXTURES / adapter_name
    async with PoliteClient(cache_ttl_seconds=0) as inner:
        client = RecordingClient(inner, out)
        raws = await adapter.fetch_jobs(ref, client)
    jobs = [finalize_job(adapter.normalize(r, ref)) for r in raws]
    (out / "expected.json").write_text(
        json.dumps(
            {
                "company": ref.model_dump(),
                "job_count": len(jobs),
                "first_job": jobs[0].model_dump(mode="json") if jobs else None,
            },
            indent=1,
        )
    )
    print(f"recorded {len(jobs)} jobs into {out}")


if __name__ == "__main__":
    if sys.argv[2:3] == ["--replay"]:
        asyncio.run(replay(sys.argv[1]))
    else:
        asyncio.run(main(sys.argv[1], sys.argv[2]))
