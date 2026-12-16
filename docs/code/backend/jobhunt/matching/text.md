# `backend/jobhunt/matching/text.py`

**Source:** [text.py](../../../../../backend/jobhunt/matching/text.py)
**In one sentence:** The text rules of the scoring: normalise a job title to its core and level word, cut the requirements section out of a description, find dictionary skills in text, and read a years-of-experience band from a description.

## What it does

These rules were copied from the scoring notebook. Every word list and pattern comes from [`scoring.yaml`](../../../../../scoring.yaml) through the section objects of [config.py](config.md); none is written in code. Every function accepts `None` or a non-string and returns its empty result, so a job with no description is scored without one instead of failing. The module uses no numpy.

Patterns are compiled once each (`_rx`, an `lru_cache` of 256 entries) because a checked config never changes.

## Where it fits

- **Called by:** [run.py](run.md) (all four rules) and [scores.py](scores.md) (`normalize_title` for resume titles, `SkillMatcher` for resume skills).
- **Depends on:** [config.py](config.md) section types (`TitleConfig`, `RequirementsConfig`, `DescriptionYears`, `ScoringConfig`).
- **DB tables / files:** none.

## Functions and classes

### `normalize_title(title, cfg: TitleConfig) -> (core, level)`
- **What it does:** turns a job or resume title into a **core title** (what the job is) and a **level word** (how senior). Example: `Sr. Software Engineer II (Remote)` gives `("software engineer ii", "senior")`.
- **Steps:** lower-case; remove bracketed parts (`bracket_pattern`); apply `spelling_merges` in order; split into words (`token_pattern`); drop words matching `drop_word_pattern` (grade codes, numbers, "years"); expand `abbreviations` (one word may become several, `swe` → `software engineer`); the first word found in `level_words` gives the level; remove level words and `noise_words`.
- **Returns:** the remaining words joined by spaces. If nothing is left, the core is the cleaned title itself. An empty or missing title gives `("", None)`.
- **Note:** only the first level word sets `level`, but every level word is removed from the core.

### `requirements_section(text, cfg: RequirementsConfig) -> str | None`
- **What it does:** finds the first line that is a requirements heading and returns the lines after it, up to the next end heading (benefits, about us, nice-to-have, ...).
- **Heading test (`_is_heading`):** the line, stripped of spaces and `heading_strip_chars`, is 1 to `heading_max_chars` characters long and matches the pattern (`heading_pattern` to start, `end_heading_pattern` to stop). A longer line is treated as a sentence.
- **Returns:** the section text, or `None` when there is no heading or the section is empty.

### `requirements_text(text, cfg: ScoringConfig) -> str`
- The requirements section, else the first `requirements.fallback_chars` characters of the description. `""` for a missing description.

### `class SkillMatcher(cfg: RequirementsConfig, resume_skills=())`
- **What it does:** finds the dictionary skills (`requirements.skills`: skill name → aliases) mentioned in a text.
- **Matching rules:** the longest alias wins (aliases are tried longest first); an alias must not touch a character from `alias_boundary_chars` on either side (so `java` does not match inside `javascript`, and `c++` is one alias); aliases in `case_sensitive_aliases` match only in that exact case (`Go` the language, not "go" the verb), the rest ignore case.
- **Resume skills:** `resume_skills` are the resume's `(name, canonical_name)` pairs. Each is added to the dictionary, as the notebook did, so a job asking for a skill the dictionary lacks but the resume has is still found. If one of its spellings is already an alias of a dictionary skill, it is not added again (so no alias ever names two skills). An added skill is named by its canonical name when it has one.
- `skills` (property): the set of skill names it can return.
- `find(text) -> set[str]`: the skill names mentioned in the text; empty for empty or non-string input.

### `years_from_description(text, cfg: DescriptionYears) -> (min, max) | None`
- **What it does:** reads an experience band from free text. `3-5 years of experience` gives `(3.0, 5.0)`; `5+ years experience` gives `(5.0, None)`.
- **Rules:** split the text into sentences (`sentence_split_pattern`); skip sentences longer than `max_sentence_chars`; the first sentence that matches `context_pattern` (mentions experience) and `years_pattern` wins, provided the minimum is at most `max_min_years` and the maximum (if any) is between the minimum and `max_max_years` ("40 years" is usually a company's age). If no sentence qualifies, a phrase matching `fresher_pattern` (`entry-level`, `freshers`, ...) gives `fresher_years`.
- **Returns:** `None` when nothing is found.

## Gotchas and limits

- Skills are searched in the requirements text only (section or fallback), not in the whole description. The years band, in [run.py](run.md), is read from the whole description.
- When no requirements heading is found, the fallback is the start of the description, which often holds the company introduction rather than requirements.
