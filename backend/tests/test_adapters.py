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


EXTRA = Path(__file__).parent / "fixtures_extra"


@pytest.mark.parametrize("name", sorted(p.name for p in EXTRA.iterdir() if p.is_dir()))
def test_custom_json_mode_fixtures(name):
    """Extra custom_json modes, each recorded from a real site:
    embedded (Next.js payload, Upstox), angular (Angular serverApp-state, ideaForge),
    detail (per-job detail requests, MediBuddy)."""
    d = EXTRA / name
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
    assert all((j.experience_min_years is None) or j.experience_raw for j in jobs)
    if name == "custom_json_detail":  # full descriptions came from the detail endpoint
        assert sum(1 for j in jobs if j.description_html) > len(jobs) // 2
        assert not any((j.description_text or "").strip().upper() == "NA" for j in jobs)


def test_html_cards_pick_options():
    from selectolax.lexbor import LexborHTMLParser

    from jobhunt.adapters.html_cards import _pick

    tree = LexborHTMLParser(
        '<div class="tab-pane" id="deeplearning"><div class="job">'
        '<p><img src="/i/location-icon.png"><span>Bengaluru</span></p>'
        "<h5>Engineer <b>New</b></h5></div></div>"
    )
    card = tree.css_first("div.job")
    labels = {"deeplearning": "Deep Learning"}
    assert (
        _pick(card, {"ancestor": "div.tab-pane", "attr": "id", "map": labels}, "")
        == "Deep Learning"
    )
    assert (
        _pick(card, {"ancestor": "div.tab-pane", "attr": "id", "map": {}}, "") is None
    )  # unmapped
    assert _pick(card, {"css": "img[src*='location-icon']", "parent_text": True}, "") == "Bengaluru"
    assert _pick(card, {"css": "h5", "own_text": True}, "") == "Engineer"


def test_location_variants():
    from jobhunt.adapters.base import parse_human_date, parse_location

    assert parse_location("India Remote").country == "India"
    assert parse_location("Bengaluru Hybrid").city == "Bengaluru"
    assert parse_location("Delhi&Mumbai").city == "Delhi"
    assert parse_location("Daman & Diu").city is None
    assert str(parse_human_date("18th Jun 2024")) == "2024-06-18"
