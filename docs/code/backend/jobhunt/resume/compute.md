# `backend/jobhunt/resume/compute.py`

**Source:** [compute.py](../../../../../backend/jobhunt/resume/compute.py)
**In one sentence:** Works out numbers from the extracted dates in Python (years of experience, first job, highest degree, graduation year, years and last use per skill), because LLMs are unreliable at date arithmetic.

## What it does

After [extract.py](extract.md) returns the facts, `compute(facts)` derives a `ResumeComputed`,
stored as `resume_profiles.computed`. The rules:

- **Months, not days.** Every date is turned into a month count (`year * 12 + month - 1`).
- **Missing months.** A start with no month counts as January; an end with no month as
  December. A date with no year is ignored.
- **Current or future ends** are cut at the current month. A current role, or one with no end
  date, runs to today.
- **Inclusive.** A role from January to January counts as one month.
- **Overlaps are merged.** Two jobs held at the same time count once, so a side contract during a
  full-time job does not add years.
- **Internships** are left out of `years_experience` and `first_job_start`, and included in
  `years_experience_incl_internships`.

Example: a full-time role from 2021-07 to now (December 2026) and a contract 2022-01 to 2022-12
that overlaps it give `years_experience = 5.5` (66 months, the contract adds nothing).

## Where it fits

- **Called by:** [api/resumes.py](../api/resumes.md) `extract_resume`, right after a successful
  extraction. Not called again later, so the numbers are as of the extraction date.
- **Read by:** job matching ([matching/scores.py](../matching/scores.md) `candidate_years` uses
  `years_experience`, else the model's seniority); the [Resumes page](../../../frontend/src/pages/Resumes.md)
  ("Computed from dates" card, skill years).
- **Depends on:** [schema.py](schema.md) (`ResumeFacts`, `Experience`, `PartialDate`).
- **Tested by:** `backend/tests/test_resume_compute.py`.
- No database, files or network.

## Functions and classes

### `class ResumeComputed`
| Field | Meaning |
|---|---|
| `years_experience` | Merged years of every role except internships, to one decimal; `None` with no dated role |
| `years_experience_incl_internships` | The same with internships |
| `first_job_start` | `"YYYY-MM"` of the earliest non-internship role |
| `highest_degree` | Highest `degree_level` among `doctorate`, `master`, `bachelor`, `associate`, `diploma` that has an end year |
| `graduation_year` | End year of that degree |
| `years_since_graduation` | Current year minus `graduation_year` |
| `skill_years` | Canonical skill → merged years of the roles whose `skills_used` name it (internships included) |
| `skill_last_used` | Canonical skill → `"current"` if a current role uses it, else `"YYYY-MM"` of the last month of the latest role that used it |

### `compute(facts, today=None) -> ResumeComputed`
- **What it does:** the rules above. `today` defaults to `date.today()` (tests pass a fixed date).
- **Skill names:** every skill's `name` and `canonical_name` (lower-cased) map to its
  `canonical_name`, so `skills_used` entries written either way are counted together. An entry
  that matches neither is kept under its own spelling.

### Helpers
- `_month(d, end)`: a `PartialDate` as a month count, filling a missing month with January (start)
  or December (end); `None` without a year.
- `_span(exp, today_m)`: a role's `(start, end + 1)` in months, cut at today; `None` without a
  start, or when the end is before the start.
- `_merged_years(spans)`: merges overlapping spans and returns the total in years (one decimal).
- `_fmt(m)`: a month count as `"YYYY-MM"`.

## Gotchas and limits

- A role without a start year is left out of every number, even if its end is known.
- `certificate`, `high_school` and `other` degrees never count as the highest degree, and a degree
  without an end year is ignored (a degree in progress has no graduation year).
- The numbers do not update by themselves: a current role's years grow only when the resume is
  extracted again.
