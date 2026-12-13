from datetime import date

from jobhunt.resume.compute import compute
from jobhunt.resume.schema import Contact, Education, Experience, PartialDate, ResumeFacts, Skill


def _d(y, m=None):
    return PartialDate(year=y, month=m)


def test_years_merge_overlaps_and_skip_internships():
    facts = ResumeFacts(
        contact=Contact(),
        experience=[
            Experience(
                company="A",
                title="SWE",
                start=_d(2021, 7),
                is_current=True,
                skills_used=["Go", "Postgres"],
            ),
            Experience(
                company="B",
                title="Side gig",
                employment_type="contract",
                start=_d(2022, 1),
                end=_d(2022, 12),
                skills_used=["Go"],
            ),  # overlaps A
            Experience(
                company="C",
                title="Intern",
                employment_type="internship",
                start=_d(2021, 1),
                end=_d(2021, 6),
                skills_used=["Python"],
            ),
        ],
        education=[
            Education(institution="X", degree_level="bachelor", end=_d(2021)),
            Education(institution="Y", degree_level="certificate", end=_d(2023)),
        ],
        skills=[
            Skill(
                name="Postgres",
                canonical_name="PostgreSQL",
                category="database",
                evidence="used_in_experience",
            )
        ],
    )
    c = compute(facts, today=date(2026, 12, 13))
    assert c.years_experience == 5.5  # Jul 2021 – Dec 2026, side gig not double counted
    assert c.years_experience_incl_internships == 6.0
    assert c.first_job_start == "2021-07"
    assert c.highest_degree == "bachelor" and c.years_since_graduation == 5
    assert c.skill_years == {"Go": 5.5, "PostgreSQL": 5.5, "Python": 0.5}
    assert c.skill_last_used["Python"] == "2021-06" and c.skill_last_used["Go"] == "current"


def test_year_only_dates_and_no_experience():
    facts = ResumeFacts(
        contact=Contact(),
        experience=[Experience(company="A", title="Dev", start=_d(2019), end=_d(2020))],
    )
    assert compute(facts, today=date(2026, 1, 1)).years_experience == 2.0
    assert compute(ResumeFacts(contact=Contact()), today=date(2026, 1, 1)).years_experience is None
