# `backend/jobhunt/resume/schema.py`

**Source:** [schema.py](../../../../../backend/jobhunt/resume/schema.py)
**In one sentence:** The shape of a parsed resume, as Pydantic models: what the LLM must return in its one call, and what is stored in `resume_profiles.parsed`.

## What it does

`ParsedResume` has two layers that come back from the model together:

- **`facts`** (`ResumeFacts`): only what the resume says, copied into fixed slots as written. No
  arithmetic and no guessing; a value the resume does not give stays null or an empty list.
- **`inferred`** (`ResumeInferred`): the model's own judgement as a recruiter (seniority, the job
  titles the person would fit, strengths), each with a reason where it matters, so the page can
  show it as a guess.

Durations (total years, years per skill) are **not** in the schema. LLMs are unreliable at date
arithmetic, so [compute.py](compute.md) works them out from the dates afterwards.

The models are kept deliberately flat: no unions, only `Literal` choices and nullable fields, so
the same schema works as native structured output on Gemini, Claude or OpenAI. The `description`
of a `Field` is sent to the model as an instruction for that field.

## Where it fits

- **Used by:** [extract.py](extract.md) (`ParsedResume` is the output type of the LLM agent),
  [compute.py](compute.md) (reads `ResumeFacts`, `Experience`, `PartialDate`),
  [api/resumes.py](../api/resumes.md) (`SCHEMA_VERSION`, stored with each extraction),
  `backend/tests/test_resume_compute.py`.
- **Mirrored by hand** in the frontend's `frontend/src/lib/resume.ts` (TypeScript types used by
  the [Resumes page](../../../frontend/src/pages/Resumes.md)); nothing checks that the two agree.
- **Read as plain JSON** (not through these models) by job matching:
  [matching/scores.py](../matching/scores.md) takes `inferred.target_roles`,
  `facts.experience` titles, `facts.skills` and `inferred.seniority` from the stored dict.
- No database or file access.

## Functions and classes

### `SCHEMA_VERSION = 1`
- Stored in `resume_profiles.schema_version` with every extraction and copied onto each match run
  (`match_runs.resume_schema_version`). Bump it when a change makes old stored profiles look
  different.

### Building blocks
- `PartialDate`: `year`, `month` (1–12), both nullable. Month stays null when the resume gives
  only a year.
- `Location`: `city`, `state`, `country`.
- `Link`: `kind` (`linkedin`, `github`, `portfolio`, `website`, `other`) and `url`.
- `Contact`: `name`, `email`, `phone`, `location`, `links`.

### `Experience`
One job, internship or engagement: `company`, `title` (both required), `employment_type`
(`full_time`, `part_time`, `internship`, `contract`, `freelance`, `other`, or null), `location`,
`workplace_type` (`onsite`, `hybrid`, `remote`), `start`, `end` (null when current), `is_current`,
`dates_raw` (the dates as written), `description`, `bullets`, `achievements` (outcomes with a number
or clear result), `skills_used` (technologies this role's own text shows), `team_size_managed`
(only if stated).

### `Education`
`institution`, `degree_level` (`high_school`, `diploma`, `associate`, `bachelor`, `master`,
`doctorate`, `certificate`, `other`), `degree_name`, `field_of_study`, `start`, `end`, `grade` (as
written), `honors`, `coursework`.

### `Skill`
- `name` (as written) and `canonical_name` (standard spelling, e.g. `k8s` → `Kubernetes`).
- `category`: `language`, `framework`, `library`, `database`, `cloud`, `tool`, `platform`,
  `methodology`, `domain`, `soft`, `other`.
- `evidence`: the strongest place the skill appears: `used_in_experience`, `used_in_project` or
  `listed_only`. Job matching weights a skill by this value.

### Other sections
`Project` (`name`, `description`, `technologies`, `url`, dates), `Certification` (`name`, `issuer`,
`date`), `Award` (`title`, `issuer`, `date`, `description`), `Publication` (`title`, `venue`,
`date`, `url`), `Extracurricular` (`kind`: `leadership`, `volunteering`, `club`, `sport`,
`competition`, `open_source`, `teaching`, `other`; `organization`, `role`, `description`, dates),
`SpokenLanguage` (`language`, `proficiency` as written), `OtherSection` (`heading`, `content`:
anything that fits no slot, so nothing on the resume is lost).

### `ResumeFacts`
`contact` (required), `summary` (the resume's own summary, as written), `experience` (newest
first), `education`, `skills` (deduplicated by `canonical_name`), `projects`, `certifications`,
`awards`, `publications`, `extracurriculars`, `interests`, `languages`, `other_sections`.

### `TargetRole`
`title` (a job title as companies post it), `fit` (`core` = what the person does now; `adjacent` =
a close sideways move; `stretch` = a step up or a bigger change that is still plausible), `reason`.

### `ResumeInferred`
`headline` (one line, written by the model), `seniority` (`intern`, `entry`, `mid`, `senior`,
`staff`, `principal`, `manager`, `director`, `executive`) and `seniority_reason`,
`primary_function`, `domains`, `target_roles` (asked for 3–5 core, 2–4 adjacent, 1–3 stretch),
`strengths` (up to 5), `search_keywords`.

### `ParsedResume`
`facts` + `inferred`: the single structured output of one LLM call.

## Gotchas and limits

- The order `experience` is in matters to matching: the first entry is treated as the most
  recent title (`past_title_weights.most_recent` in `scoring.yaml`). The model is asked for
  newest first; nothing re-sorts it.
- `skills_used` on a job is asked to use the exact `canonical_name` of the matching skill;
  [compute.py](compute.md) also maps raw spellings back to canonical names, but a skill the model
  spells differently in both places counts as two skills.
- Changing a field's `description` changes the instructions the model gets, and so can change
  results, without changing `SCHEMA_VERSION`.
