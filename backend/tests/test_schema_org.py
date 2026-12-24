"""schema.org JobPosting shapes seen on real careers sites (India discovery, 2026-12-24)."""

from jobhunt.adapters import generic_browser
from jobhunt.adapters.base import CompanyRef, RawJob
from jobhunt.adapters.schema_org import job_posting, posting_location


def test_address_given_as_a_list():
    """Hilti: `address` is a list. It used to crash the whole company's run."""
    place = {"addressLocality": "Pune", "addressRegion": "Maharashtra", "addressCountry": "India"}
    posting = {"jobLocation": [{"@type": "Place", "address": [place, "Remote", None]}]}
    assert posting_location(posting) == "Pune, Maharashtra, India; Remote"


def test_plain_address_still_works():
    posting = {"jobLocation": {"address": {"addressLocality": "Pune", "addressCountry": "IN"}}}
    assert posting_location(posting) == "Pune, IN"


def test_raw_line_breaks_inside_a_json_string():
    """Radisson: 137 of 156 job pages were skipped as having no job data."""
    page = (
        '<script type="application/ld+json">'
        '{"@type": "JobPosting", "title": "Chef", "description": "Line one\nLine two"}</script>'
    )
    posting = job_posting(page)
    assert posting and posting["title"] == "Chef"
    assert posting["description"] == "Line one\nLine two"


def test_location_selector_used_when_job_data_has_no_location(monkeypatch):
    """Harman and MetLife: the JobPosting has a title and date but no jobLocation."""
    monkeypatch.setattr(
        generic_browser, "load_config", lambda *a: {"selectors": {"location": ".loc"}}
    )
    raw = RawJob(
        source_id=None,
        source_url="https://example.com/job/12345",
        listing={"@type": "JobPosting", "title": "Engineer"},
        page_html='<p class="loc">Pune, India</p>',
    )
    job = generic_browser.GenericBrowserAdapter().normalize(
        raw, CompanyRef(name="Example", slug="example")
    )
    assert job.location_raw == "Pune, India"
