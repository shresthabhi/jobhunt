"""One LLM call: resume file in, ``ParsedResume`` (facts + inferred) out.

Built on pydantic-ai so the provider is a setting, not code: ``JOBHUNT_RESUME_MODEL`` is
``google:gemini-3.5-flash`` today and could be ``anthropic:claude-sonnet-5-5`` tomorrow. The
schema is sent as the provider's native structured-output format and the reply is validated
against the Pydantic models in ``schema.py`` (pydantic-ai retries if it doesn't validate).
"""

from dataclasses import dataclass
from datetime import date

from pydantic_ai import Agent, BinaryContent, NativeOutput
from pydantic_ai.models import Model

from jobhunt.resume.schema import ParsedResume
from jobhunt.settings import get_settings

INSTRUCTIONS = """\
You read resumes and return them as structured data.

The `facts` part must contain only what the resume says:
- Copy text as written (titles, bullets, company names). Do not improve or summarise it.
- Dates: fill year and month only when written. "2021 – Present" means is_current=true, end=null.
- Never invent values. Leave a field null or a list empty when the resume doesn't say.
- `skills`: every skill from the skills section AND every technology named in jobs or projects,
  once each. `evidence` is the strongest place it appears.
- `skills_used` on a job: technologies that job's own text mentions, spelled exactly as the
  matching skill's `canonical_name`.
- Hobbies go in `interests`; clubs, sports, volunteering, hackathons, leadership go in
  `extracurriculars`. Anything else that has no slot goes in `other_sections`.

The `inferred` part is your own judgement as a recruiter:
- Base seniority on years, scope and ownership in the text, and give the reason.
- `target_roles` are job titles as companies actually post them: core roles that match what
  the person does now, adjacent roles a short step sideways, and stretch roles a step up or a
  bigger change that is still realistic. Give a one-line reason for each.
"""

# Formats the models read natively. Word files would need converting first.
MEDIA_TYPES = {".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/plain"}


@dataclass
class Extraction:
    parsed: ParsedResume
    model: str
    input_tokens: int | None
    output_tokens: int | None  # includes reasoning_tokens (the model's hidden thinking)
    reasoning_tokens: int | None
    cost_usd: float | None  # pydantic-ai's estimate from public prices; None if model unknown


def _model(name: str) -> Model | str:
    """Build the model with its key from settings; other providers read their own env key."""
    provider, _, model_name = name.partition(":")
    if provider in ("google", "google-gla"):
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider

        key = get_settings().gemini_api_key
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set in .env")
        return GoogleModel(model_name, provider=GoogleProvider(api_key=key.get_secret_value()))
    return name


def _agent(model: str) -> Agent[None, ParsedResume]:
    return Agent(
        _model(model),
        output_type=NativeOutput(ParsedResume),
        instructions=[INSTRUCTIONS, lambda: f"Today's date is {date.today():%B %Y}."],
        retries=2,
        model_settings={"temperature": 0},
    )


async def extract(content: bytes, media_type: str, model: str | None = None) -> Extraction:
    model = model or get_settings().resume_model
    if media_type == "text/plain":
        prompt = ["Resume text:\n\n" + content.decode("utf-8", errors="replace")]
    else:
        prompt = ["The resume is attached.", BinaryContent(data=content, media_type=media_type)]
    result = await _agent(model).run(prompt)
    usage = result.usage
    return Extraction(
        parsed=result.output,
        model=model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        reasoning_tokens=usage.output_reasoning_tokens,
        cost_usd=float(usage.cost) if getattr(usage, "cost", None) is not None else None,
    )
