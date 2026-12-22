# `backend/jobhunt/resume/`: reading a resume

Turns an uploaded resume file into structured data, on request. One LLM call returns two layers
together: **facts** (only what the resume says, copied into fixed slots) and **inferred** (the
model's own judgement: seniority, the job titles the person would fit, strengths). Durations are
not asked of the model; Python works them out from the dates afterwards.

The API endpoints that use this package are in [api/resumes.py](../api/resumes.md). The result is
stored on the `resume_profiles` row ([database-design.md §3.8](../../../../database-design.md#38-resume_profiles--uploaded-resumes))
and read by job matching ([matching/scores.py](../matching/scores.md) takes the titles, skills and
years from it). The end-to-end flow, from upload to a match run, is drawn in
[workflows/4-job-matching.md](../../../../workflows/4-job-matching.md).

## Files

| File | Summary |
|---|---|
| [\_\_init\_\_.py](__init__.md) | Empty package marker. |
| [schema.py](schema.md) | The Pydantic models of a parsed resume (`ParsedResume` = `facts` + `inferred`), sent to the model as its required output format, and `SCHEMA_VERSION`. |
| [extract.py](extract.md) | The one LLM call: file bytes in, validated `ParsedResume` out, with token counts and cost. The provider is a setting (`JOBHUNT_RESUME_MODEL`). |
| [compute.py](compute.md) | Numbers derived in Python from the extracted dates: years of experience (with and without internships), first job, highest degree, graduation year, years per skill. |

## How the pieces fit

```
POST /resumes/{id}/extract  (api/resumes.py)
  └─ extract(file bytes, media type)            extract.py   → ParsedResume (schema.py)
  └─ compute(parsed.facts)                      compute.py   → ResumeComputed
  └─ resume_profiles.parsed   = ParsedResume as JSON
     resume_profiles.computed = ResumeComputed as JSON
```

## Privacy

Extraction is the only point where a resume leaves the machine: the file (or, for TXT/MD, its
text) is sent to the provider named in `JOBHUNT_RESUME_MODEL`. Nothing in this package runs
unless the user clicks "Extract content" (or "Re-extract") on the Resumes page.
