"""SuccessFactors job pages whose text the reader used to miss (markup cut down from real pages)."""

import pytest

from jobhunt.adapters.base import CompanyRef, RawJob
from jobhunt.adapters.successfactors import SuccessFactorsAdapter, parse_job_page

URL = "https://careers.example.com/job/Pune-Engineer/101/"


def token(label: str | None, value: str, attrs: str = "") -> str:
    head = f'<span class="joblayouttoken-label" role="heading">{label}: </span>' if label else ""
    return (
        f'<div class="joblayouttoken displayDTM">{head}'
        f'<span class="rtltextaligneligible" {attrs}>{value}</span></div>'
    )


def page(*tokens: str) -> str:
    return f'<html><body><div class="jobDisplayShell">{"".join(tokens)}</div></body></html>'


def normalize(html: str, **listing):
    raw = RawJob(source_id="101", source_url=URL, listing=listing, detail=parse_job_page(html))
    company = CompanyRef(name="Example", slug="example", platform="SAP SuccessFactors")
    return SuccessFactorsAdapter().normalize(raw, company)


@pytest.mark.parametrize(
    "label",
    ["Job Description", "Description", "Description de l’emploi", "Description de l'emploi"],
)
def test_description_found_by_its_label(label):
    """Sansera, Jubilant: no property ids, only the label says which token is the text."""
    job = normalize(page(token("Job Title", "Engineer"), token(label, "<p>Runs the plant.</p>")))
    assert job.description_text == "Runs the plant."
    assert job.role_title == "Engineer"


def test_other_description_like_labels_stay_labels():
    detail = parse_job_page(page(token("Job Title", "Engineer"),
                                 token("Job Description Language", "English")))  # fmt: skip
    assert detail["description_html"] is None
    assert detail["labels"]["Job Description Language"] == "English"


def test_page_without_a_title_keeps_its_text():
    """Knorr-Bremse: the title is only inside the text, so the list row supplies it."""
    html = page(
        token(None, "<b>Intern</b><p>Join us.</p>", 'data-careersite-propertyid="description"')
    )
    job = normalize(html, title="Intern - GSI")
    assert "Join us." in job.description_text
    assert job.role_title == "Intern - GSI"


def test_page_with_neither_title_nor_text_is_not_a_job():
    assert parse_job_page(page(token("Req Id", "2583"))) is None
    empty = token(None, " ", 'data-careersite-propertyid="description"')
    assert parse_job_page(page(empty)) is None
