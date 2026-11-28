"""Every adapter runs against recorded real responses (tests/fixtures/<adapter>/), no network.

Re-record with: uv run python -m jobhunt.adapters.record_fixture <adapter> "<Company>"
"""

import asyncio
import json
from pathlib import Path

import pytest

from jobhunt.adapters.base import CompanyRef, finalize_job
from jobhunt.adapters.registry import ADAPTERS, adapter_by_name
from jobhunt.crawl.recording import ReplayClient

FIXTURES = Path(__file__).parent / "fixtures"
RECORDED = sorted(p.name for p in FIXTURES.iterdir() if (p / "expected.json").exists())


def _run(name: str):
    expected = json.loads((FIXTURES / name / "expected.json").read_text())
    ref = CompanyRef(**expected["company"])
    adapter = adapter_by_name(name)
    client = ReplayClient(FIXTURES / name)
    raws = asyncio.run(adapter.fetch_jobs(ref, client))
    jobs = [finalize_job(adapter.normalize(r, ref)) for r in raws]
    return expected, adapter, ref, client, jobs


def test_every_adapter_has_a_fixture():
    # An adapter may only lack a fixture if it states why it couldn't be recorded live.
    missing = {a.name for a in ADAPTERS if not getattr(a, "unverified_reason", None)} - set(
        RECORDED
    )
    assert not missing, f"adapters without recorded fixtures: {missing}"


@pytest.mark.parametrize("name", RECORDED)
def test_adapter_replays_fixture(name):
    expected, adapter, ref, client, jobs = _run(name)
    assert client.missed == [], f"unrecorded requests: {client.missed[:3]}"
    assert adapter.can_handle(ref)
    assert len(jobs) == expected["job_count"] > 0
    assert jobs[0].model_dump(mode="json") == expected["first_job"]


@pytest.mark.parametrize("name", RECORDED)
def test_adapter_output_is_sane(name):
    _, _, ref, _, jobs = _run(name)
    ids = [j.job_id for j in jobs]
    assert all(ids) and len(set(ids)) == len(ids), "job ids must be present and unique"
    for j in jobs:
        assert j.company_name == ref.name
        assert j.role_title, f"missing title for {j.job_id}"
        assert j.source_url
        if j.salary_min is not None:  # salary only when the source states one
            assert j.salary_raw or j.salary_currency
        if j.experience_min_years is not None:
            assert j.experience_raw


def test_custom_json_embedded_page_fixture():
    """custom_json `embedded:` mode (JSON inside a Next.js page), recorded from Upstox."""
    d = Path(__file__).parent / "fixtures_extra" / "custom_json_embedded"
    expected = json.loads((d / "expected.json").read_text())
    ref = CompanyRef(**expected["company"])
    adapter = adapter_by_name("custom_json")
    client = ReplayClient(d)
    raws = asyncio.run(adapter.fetch_jobs(ref, client))
    jobs = [finalize_job(adapter.normalize(r, ref)) for r in raws]
    assert client.missed == []
    assert len(jobs) == expected["job_count"] > 0
    assert jobs[0].model_dump(mode="json") == expected["first_job"]
    assert len({j.job_id for j in jobs}) == len(jobs)
    # experience only where the text states an "N-M years" phrase
    assert all((j.experience_min_years is None) == (j.experience_raw is None) for j in jobs)
