# `backend/jobhunt/classify.py`

**Source:** [classify.py](../../../../backend/jobhunt/classify.py)
**In one sentence:** Puts each job into a skill category (such as "Cybersecurity" or "Software Engineering") and a seniority level (Junior, Mid, Senior, Unclear) using fixed text rules on what the source states.

## What it does

The analytics page wants to answer questions like "how many senior data jobs are open in India?". Sources rarely say "category" or "level" directly, so this module derives them with *regular expressions* (text patterns) applied to the job title, department, experience field and description. It does not guess beyond its rules: when nothing matches, the answer is "Other / unclear from title" or "Unclear".

**Category:** the lower-cased title is checked against an ordered list of 19 categories; the first match wins. If the title matches nothing, the department is tried the same way. If still nothing, a title or department containing "engineer", "engineering", "technical", "technology" or the word "it" counts as "Software Engineering" (a generic engineering title at a tech company). Otherwise "Other / unclear from title".

**Level:** checked in this order, first answer wins:
1. Title says intern, internship, trainee, apprentice, fresher or campus → Junior.
2. The job's own `experience_min_years` → under 2 years Junior, 2 to under 6 Mid, 6 or more Senior.
3. Title says assistant/asst./deputy manager → Mid.
4. Title has junior words (junior, associate, executive, coordinator, "engineer 1", "I", …) and no senior words → Junior.
5. Title has senior words (senior, lead, principal, staff, architect, manager, director, VP, "III", "engineer 3"…) → Senior.
6. Title has mid words ("II", "engineer 2", specialist, consultant) → Mid.
7. The description states years ("3+ years", "5-8 years", "minimum 4 years", "4 years of … experience") → by years as in step 2.
8. Otherwise "Unclear".

The function also returns which rule decided (`title`, `experience field`, `description`, `none`), so the UI can show the basis.

## Where it fits

- **Used by:** [api/analytics.py](api/analytics.md) (`category`, `level`, `exp_from_text`, `OTHER`).
- **Depends on:** nothing in the project.
- No database or file access; results are computed on each request, not stored.

## Functions and classes

### `CATEGORIES`, `CAT_RX`, `OTHER`
- `CATEGORIES`: ordered `(name, pattern)` pairs. In order: Cybersecurity; Data, Analytics & AI/ML; Cloud, DevOps & Infrastructure; Enterprise Apps & ERP (SAP/Oracle/Salesforce…); QA & Testing; Hardware, Embedded & Semiconductors; Core Engineering (Mech/Elec/Mfg/Civil); Software Engineering; Product & Program Management; Design (UX/UI/Creative); IT Support & Service Desk; Customer Experience & Support; Sales & Business Development; Marketing, Content & Comms; Finance, Accounting & Risk; Legal; HR & Talent; Operations, Supply Chain & Logistics; Consulting & Business Analysis.
- `CAT_RX`: the same patterns compiled.
- `OTHER = "Other / unclear from title"`.

### `category(title, dept) -> str`
- As described above. Cached for up to 100,000 distinct (title, department) pairs, because titles repeat a lot and the rules never change at runtime.

### `SENIOR`, `JUNIOR`, `MID`
- Compiled title patterns for the level rules. `JUNIOR` treats "associate" as junior unless followed by director/manager/vice/partner/principal/architect/lead, and "assistant" unless followed by manager/director/vice.

### `EXP_RX`, `exp_from_text(text) -> int | None`
- Finds the first stated minimum years of experience in free text. Forms: "3-5 years" / "3 to 5 yrs" (takes 3), "5+ years", "minimum/min./at least 4 years", "4 years of relevant experience". Values above 30 are ignored.

### `level(title, exp_min, exp_max, desc=None) -> (level, basis)`
- As described above. `exp_max` is accepted but not used.

### `_by_years(y) -> str`
- `< 2` Junior, `< 6` Mid, otherwise Senior.

## Gotchas and limits

- Order matters: a title matching two categories gets the earlier one (for example "Security Software Engineer" is Cybersecurity). Some words appear in two lists ("payroll" in Finance and HR, "onboarding" in Customer Experience and HR); the earlier list wins.
- Short patterns can over-match: `\bai\b`, `\bit\b`, `\bca\b`, `\bba\b`, `\bbd\b` and similar match any title that contains those letters as a word.
- "Executive" and "associate" count as Junior, so "Account Executive" is Junior by title unless the experience field says otherwise.
- The experience field (step 2) beats every title word except intern/trainee, so a "Senior Engineer" listed with 1 year minimum comes out Junior.
