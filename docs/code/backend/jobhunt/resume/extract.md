# `backend/jobhunt/resume/extract.py`

**Source:** [extract.py](../../../../../backend/jobhunt/resume/extract.py)
**In one sentence:** Makes the one LLM call that reads a resume file and returns it as a validated `ParsedResume` (facts + inferred), with the model name, token counts and an estimated cost.

## What it does

It is built on **pydantic-ai**, a library that sends a prompt to any supported LLM provider and
checks the reply against a Pydantic model. The provider and model are a setting, not code:
`JOBHUNT_RESUME_MODEL` is `"<provider>:<model>"`, `google:gemini-3.5-flash` by default; switching
to, say, `anthropic:claude-sonnet-5-5` needs only that setting and the provider's API key.

The schema from [schema.py](schema.md) is sent as the provider's *native structured output*
format (the model is constrained to reply with JSON of that shape), and the reply is validated
against the Pydantic models. If it does not validate, pydantic-ai asks again, up to 2 retries.
Temperature is 0, so the same file usually gives the same result.

**What is sent:**
- A **PDF** is attached as a file (`BinaryContent`), with the line "The resume is attached."
  The model reads the PDF itself; there is no local text extraction.
- A **TXT** or **MD** file is decoded as UTF-8 (bad bytes replaced) and sent as text after
  "Resume text:".
- The fixed `INSTRUCTIONS` plus "Today's date is <Month Year>." (so "2021 – Present" can be read).

**The instructions** say, in short: in `facts`, copy text as written and never improve, summarise or
invent; fill dates only when written ("Present" means current, end null); list every skill from
the skills section and every technology named in jobs or projects, once each, with its strongest
evidence; spell `skills_used` exactly as the skill's `canonical_name`; put hobbies in
`interests`, clubs/sports/volunteering/hackathons/leadership in `extracurriculars`, and anything
else in `other_sections`. In `inferred`, judge as a recruiter: base seniority on years, scope and
ownership, with a reason; give target roles as companies post them (core, adjacent, stretch), each
with a one-line reason.

## Where it fits

- **Called by:** [api/resumes.py](../api/resumes.md) `extract_resume` (`POST /resumes/{id}/extract`),
  inside the API request (it is `async`; the browser waits about 20–50 seconds).
- **Depends on:** [schema.py](schema.md) (`ParsedResume`), [settings.py](../settings.md)
  (`resume_model`, `gemini_api_key`), the `pydantic_ai` package.
- **Network:** one call (plus up to 2 retries) to the configured provider. No database or file
  access: the caller passes the bytes in.

## Functions and classes

### `INSTRUCTIONS`
The system instructions summarised above.

### `MEDIA_TYPES`
`{".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/plain"}`: the file types the
models read natively. Also used by the upload endpoint to accept or refuse a file (Word files
would need converting first, so they are refused with 415).

### `class Extraction` (dataclass)
The result: `parsed` (`ParsedResume`), `model` (the model string used), `input_tokens`,
`output_tokens` (**includes** `reasoning_tokens`, the model's hidden thinking), `reasoning_tokens`,
`cost_usd` (pydantic-ai's estimate from public prices; `None` when the model's price is unknown).

### `_model(name) -> Model | str`
- For a `google:` / `google-gla:` model, builds a `GoogleModel` with the key from settings
  (`GEMINI_API_KEY`, or `JOBHUNT_GEMINI_API_KEY`).
- **Raises:** `RuntimeError("GEMINI_API_KEY is not set in .env")` when that key is missing.
- Any other provider string is returned as is; pydantic-ai then reads that provider's own
  environment variable (for example `ANTHROPIC_API_KEY`).

### `_agent(model) -> Agent[None, ParsedResume]`
- A pydantic-ai `Agent` with `output_type=NativeOutput(ParsedResume)`, the instructions plus
  today's month and year, `retries=2`, `temperature=0`. A new agent per call.

### `async extract(content, media_type, model=None) -> Extraction`
- **What it does:** builds the prompt for the media type, runs the agent once, and returns the
  validated output with usage numbers.
- **Inputs:** the file bytes, its media type (`application/pdf` or `text/plain`), and optionally a
  model string (default `settings.resume_model`).
- **Raises:** whatever the provider or validation raises (missing key, network error, quota,
  output that still fails validation after the retries). The caller records it on the row.

## Gotchas and limits

- The whole file is sent to an outside provider. This is the only place in the project where a
  resume leaves the machine.
- Long resumes and "thinking" models cost more: `output_tokens` already counts the reasoning, so
  do not add the two.
- `cost_usd` is an estimate; check the provider's billing for real numbers.
- The month and year in the instructions come from the API machine's clock (`date.today()`).
