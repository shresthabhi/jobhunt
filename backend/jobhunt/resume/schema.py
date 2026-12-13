"""The shape of a parsed resume: what the LLM must return, in one call.

Two layers come back together:

* ``facts``    – only what the resume says, copied into fixed slots. No arithmetic, no guessing.
* ``inferred`` – the model's own judgement (seniority, roles the person would fit), each with a
  reason, so the UI can show it as a guess and the user can correct it later.

Durations (total years, years per skill) are *not* asked of the model: ``compute.py`` works
them out from the dates, because LLMs are unreliable at date arithmetic.

Kept deliberately flat (no unions, only Literal enums and nullable fields) so the same schema
works as structured output on Gemini, Claude or OpenAI.
"""

from typing import Literal

from pydantic import BaseModel, Field

# Bump when the schema changes in a way that makes old stored profiles look different.
SCHEMA_VERSION = 1


class PartialDate(BaseModel):
    """A resume date, often only a year. Leave month null when the resume gives no month."""

    year: int | None = None
    month: int | None = Field(None, ge=1, le=12)


class Location(BaseModel):
    city: str | None = None
    state: str | None = None
    country: str | None = None


class Link(BaseModel):
    kind: Literal["linkedin", "github", "portfolio", "website", "other"]
    url: str


class Contact(BaseModel):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    location: Location | None = None
    links: list[Link] = []


class Experience(BaseModel):
    company: str
    title: str
    employment_type: (
        Literal["full_time", "part_time", "internship", "contract", "freelance", "other"] | None
    ) = None
    location: Location | None = None
    workplace_type: Literal["onsite", "hybrid", "remote"] | None = None
    start: PartialDate | None = None
    end: PartialDate | None = Field(None, description="Null when the role is current")
    is_current: bool = False
    dates_raw: str | None = Field(None, description="The dates exactly as written")
    description: str | None = Field(None, description="Any paragraph text, as written")
    bullets: list[str] = Field([], description="Each bullet point, as written")
    achievements: list[str] = Field(
        [], description="Outcomes with a number or clear result, e.g. 'cut latency 40%'"
    )
    skills_used: list[str] = Field(
        [], description="Technologies or skills this role's text shows were used"
    )
    team_size_managed: int | None = Field(None, description="Only if the resume states it")


class Education(BaseModel):
    institution: str
    degree_level: (
        Literal[
            "high_school",
            "diploma",
            "associate",
            "bachelor",
            "master",
            "doctorate",
            "certificate",
            "other",
        ]
        | None
    ) = None
    degree_name: str | None = Field(None, description="e.g. 'B.Tech', 'MBA', 'M.S.'")
    field_of_study: str | None = None
    start: PartialDate | None = None
    end: PartialDate | None = None
    grade: str | None = Field(None, description="GPA/CGPA/percentage exactly as written")
    honors: list[str] = []
    coursework: list[str] = []


class Skill(BaseModel):
    name: str = Field(description="As written on the resume")
    canonical_name: str = Field(description="Standard spelling, e.g. 'k8s' -> 'Kubernetes'")
    category: Literal[
        "language",
        "framework",
        "library",
        "database",
        "cloud",
        "tool",
        "platform",
        "methodology",
        "domain",
        "soft",
        "other",
    ]
    evidence: Literal["listed_only", "used_in_experience", "used_in_project"] = Field(
        description="Strongest place it appears: in a job, in a project, or only in a list"
    )


class Project(BaseModel):
    name: str
    description: str | None = None
    technologies: list[str] = []
    url: str | None = None
    start: PartialDate | None = None
    end: PartialDate | None = None


class Certification(BaseModel):
    name: str
    issuer: str | None = None
    date: PartialDate | None = None


class Award(BaseModel):
    title: str
    issuer: str | None = None
    date: PartialDate | None = None
    description: str | None = None


class Publication(BaseModel):
    title: str
    venue: str | None = None
    date: PartialDate | None = None
    url: str | None = None


class Extracurricular(BaseModel):
    kind: Literal[
        "leadership",
        "volunteering",
        "club",
        "sport",
        "competition",
        "open_source",
        "teaching",
        "other",
    ]
    organization: str | None = None
    role: str | None = None
    description: str | None = None
    start: PartialDate | None = None
    end: PartialDate | None = None


class SpokenLanguage(BaseModel):
    language: str
    proficiency: str | None = Field(None, description="As written, e.g. 'native', 'B2'")


class OtherSection(BaseModel):
    """Anything that fits none of the slots above, so nothing on the resume is lost."""

    heading: str
    content: str


class ResumeFacts(BaseModel):
    contact: Contact
    summary: str | None = Field(None, description="The resume's own summary/objective, as written")
    experience: list[Experience] = Field([], description="Newest first")
    education: list[Education] = []
    skills: list[Skill] = Field([], description="Every skill, deduplicated by canonical_name")
    projects: list[Project] = []
    certifications: list[Certification] = []
    awards: list[Award] = []
    publications: list[Publication] = []
    extracurriculars: list[Extracurricular] = []
    interests: list[str] = Field([], description="Hobbies and interests")
    languages: list[SpokenLanguage] = []
    other_sections: list[OtherSection] = []


class TargetRole(BaseModel):
    title: str = Field(
        description="A job title as companies post it, e.g. 'Senior Backend Engineer'"
    )
    fit: Literal["core", "adjacent", "stretch"] = Field(
        description="core = what they do now; adjacent = a close sideways move; "
        "stretch = a step up or a bigger change that is still plausible"
    )
    reason: str


class ResumeInferred(BaseModel):
    headline: str = Field(description="One line describing the person, written by you")
    seniority: Literal[
        "intern",
        "entry",
        "mid",
        "senior",
        "staff",
        "principal",
        "manager",
        "director",
        "executive",
    ]
    seniority_reason: str
    primary_function: str = Field(description="e.g. 'Backend engineering', 'Product design'")
    domains: list[str] = Field([], description="Industries/domains, e.g. 'Fintech', 'Payments'")
    target_roles: list[TargetRole] = Field(
        description="3-5 core, 2-4 adjacent, 1-3 stretch roles this person would be open to"
    )
    strengths: list[str] = Field([], description="Up to 5, each grounded in the resume")
    search_keywords: list[str] = Field(
        [], description="Words a job posting for this person would likely contain"
    )


class ParsedResume(BaseModel):
    """The single structured output of one LLM call."""

    facts: ResumeFacts
    inferred: ResumeInferred
