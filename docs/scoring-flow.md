# How a job is scored

This page follows one match run from start to finish: how every active job gets its four
scores, which jobs are dropped, how text is cut before it is compared, how the tier is
decided, and how jobs are ranked. It uses the **numbers currently in
[`scoring.yaml`](../scoring.yaml)**, not the key names, so you can follow the arithmetic.
If you change the file, the numbers below change with it; the flow stays the same.

For the code, see [scores.py](code/backend/jobhunt/matching/scores.md),
[text.py](code/backend/jobhunt/matching/text.md) and
[run.py](code/backend/jobhunt/matching/run.md). For runs, match days and "new", see
[system design §5](system-design.md#5-job-matching). Every key is listed in
[root-files.md](code/root-files.md#scoringyaml).

## The whole flow

```mermaid
flowchart TD
    start(["Match run starts:<br/>one resume, every active job"])

    subgraph R["0 · Resume side, worked out once per run"]
        direction TB
        rt["<b>Resume titles</b><br/>target roles: core × 1.0, adjacent × 0.8, stretch × 0.6<br/>job titles: most recent × 0.9, older × 0.7<br/>(internships left out)"]
        rs["<b>Resume skills → evidence weight</b><br/>used in a job 1.0 · used in a project 0.8 · only listed 0.5"]
        ry["<b>Resume years</b><br/>years computed from the resume's dates (internships excluded)<br/>else the model's seniority: entry 0.5, junior 1.5, mid 4, senior 7 …<br/>else 3"]
    end

    start --> R
    R --> norm

    subgraph T["1 · Title score, every active job"]
        direction TB
        norm["<b>Normalise the job title</b><br/>'Sr Backend Developer (Remote)'<br/>remove brackets → expand 'sr' → take out level word 'senior'<br/>→ drop noise words ('remote', 'hybrid', 'contract' …)<br/>core = 'backend developer'"]
        ovl["<b>Word overlap</b><br/>share of the resume title's words<br/>found in the job's core title"]
        cos["<b>Embedding similarity</b><br/>cosine of the two bge-small vectors<br/>rescaled: 0.70 or less → 0, 0.90 or more → 1,<br/>straight line between"]
        tsc["<b>title = resume-title weight × (0.5 × overlap + 0.5 × similarity)</b><br/>computed against every resume title; the best one wins"]
        norm --> ovl & cos
        ovl --> tsc
        cos --> tsc
    end

    tsc --> short{"title ≥ 0.40 ?"}
    short -- no --> dropped["Dropped: not scored further,<br/>not stored"]
    short -- yes --> cut

    subgraph Q["2 · Requirements score, shortlisted jobs only"]
        direction TB
        cut["<b>Cut out the requirements text</b><br/>from the first heading line (60 chars or less) such as<br/>'Requirements', 'Qualifications', 'What you'll bring', 'Must have'<br/>up to an end heading such as 'Benefits', 'Perks',<br/>'Nice to have', 'Preferred', 'About us'<br/>no heading found → the first 3,000 chars of the description"]
        kw["<b>Keyword score</b><br/>find skills from the 89-skill dictionary in that text<br/>add up the resume's evidence weight for each (0 if the resume lacks it)<br/>÷ max(number of skills found, 3)<br/>no dictionary skill found → none"]
        emb["<b>Embedding score</b><br/>cut the text to 2,800 chars, embed it<br/>compare with each resume experience entry (cut to 1,200)<br/>best cosine, rescaled: 0.55 or less → 0, 0.75 or more → 1<br/>resume has no experience entries → none"]
        rq{"which exist?"}
        both["requirements =<br/>0.7 × keyword + 0.3 × embedding"]
        one["requirements = the one that exists"]
        zero["requirements = 0<br/>(0.35 when the job has no description at all)"]
        cut --> kw & emb
        kw --> rq
        emb --> rq
        rq -- both --> both
        rq -- one --> one
        rq -- neither --> zero
    end

    subgraph C["3 · Recency score"]
        direction TB
        age["age in days = match day − posted date<br/>(else the day the job was first seen)"]
        rec["0–3 days → 1.0<br/>3–30 days → straight line from 1.0 down to 0.5<br/>over 30 days, or no date → 0.2"]
        age --> rec
    end

    subgraph X["4 · Experience score"]
        direction TB
        s1{"years stated<br/>on the job row?"}
        s2{"description says<br/>'3-5 years of experience'?"}
        s3{"title has a<br/>level word?"}
        s4{"similar job titles<br/>have bands?"}
        c1["band as stated<br/>trust 1.0"]
        c2["band from the text<br/>('entry-level', 'freshers' → 0–2)<br/>trust 0.9"]
        c3["band from the level:<br/>intern 0–1, junior 0–2, mid 2–5,<br/>senior 5–10, lead 6–12, staff 8–15,<br/>principal 10–20<br/>trust 0.7"]
        c4["median band of up to 10 titles<br/>with cosine ≥ 0.85<br/>trust 0.6"]
        unk["band unknown<br/>experience = 0.70"]
        band["<b>Band score</b> for the resume's years<br/>no max given → max = min + 4; no min → 0<br/>inside the band → 1.0<br/>under it → −0.25 per missing year, not below 0<br/>over it → −0.10 per extra year, not below 0.30"]
        exs["experience = trust × band score + (1 − trust) × 0.70"]
        s1 -- yes --> c1
        s1 -- no --> s2
        s2 -- yes --> c2
        s2 -- no --> s3
        s3 -- yes --> c3
        s3 -- no --> s4
        s4 -- yes --> c4
        s4 -- no --> unk
        c1 & c2 & c3 & c4 --> band --> exs
    end

    both & one & zero --> age
    rec --> s1
    exs --> rnd
    unk --> rnd

    rnd["Round all four scores to 3 decimals"]

    subgraph TI["5 · Tier (recency plays no part)"]
        direction TB
        ta{"title ≥ 0.70 and<br/>requirements ≥ 0.50 and<br/>experience ≥ 0.75 ?"}
        tb{"title ≥ 0.50 and<br/>requirements ≥ 0.35 and<br/>experience ≥ 0.50 ?"}
        A["Tier A"]
        B["Tier B"]
        Cc["Tier C<br/>(title ≥ 0.40 only)"]
        ta -- yes --> A
        ta -- no --> tb
        tb -- yes --> B
        tb -- no --> Cc
    end

    rnd --> ta

    final["<b>score = 0.35 × title + 0.35 × requirements<br/>+ 0.20 × experience + 0.10 × recency</b><br/>rounded to 3 decimals"]
    A & B & Cc --> final

    rank(["Results listed by tier A → B → C,<br/>then by score, highest first<br/>A and B count as matches and can be tagged 'new'"])
    final --> rank
```

## A worked example

One job, scored with the real functions and the current config (checked by running
`scores.py` on these inputs). The resume has the target role **Backend Engineer** (fit
`core`, weight 1.0), 3 years of experience, and the skills Python (used in a job),
PostgreSQL (used in a project) and AWS (only listed). The job is posted 10 days before the
match day.

| Step | Input | Arithmetic | Result |
|---|---|---|---|
| Normalise | `Sr Backend Developer (Remote)` | brackets removed, `sr` → `senior` (level word), `remote` is a noise word | core `backend developer`, level `senior` |
| Word overlap | `backend developer` vs `backend engineer` | 1 of the resume title's 2 words found | 0.50 |
| Title similarity | cosine 0.86 | (0.86 − 0.70) ÷ (0.90 − 0.70) | 0.80 |
| **Title** | | 1.0 × (0.5 × 0.50 + 0.5 × 0.80) | **0.650** — passes the 0.40 shortlist |
| Keyword | skills found: Python, Go, PostgreSQL, Kafka, AWS | (1.0 + 0 + 0.8 + 0 + 0.5) ÷ max(5, 3) | 0.46 |
| Requirements similarity | best cosine 0.69 against the resume's experience | (0.69 − 0.55) ÷ (0.75 − 0.55) | 0.70 |
| **Requirements** | | 0.7 × 0.46 + 0.3 × 0.70 | **0.532** |
| **Recency** | 10 days old | 1.0 − 0.5 × (10 − 3) ÷ (30 − 3) | **0.870** |
| Band | no stated years; description says "5+ years of experience" | band 5 to 5 + 4 = 9; resume has 3, 2 years under: 1.0 − 0.25 × 2 | 0.50 |
| **Experience** | source `description`, trust 0.9 | 0.9 × 0.50 + 0.1 × 0.70 | **0.520** |
| Tier A? | | title 0.650 < 0.70 (and experience 0.520 < 0.75) | no |
| Tier B? | | 0.650 ≥ 0.50, 0.532 ≥ 0.35, 0.520 ≥ 0.50 | **Tier B** |
| **Score** | | 0.35 × 0.650 + 0.35 × 0.532 + 0.20 × 0.520 + 0.10 × 0.870 | **0.605** |

What would move this job to tier A: a title score of 0.70 or more (for example a closer
title, `Senior Backend Engineer`, with full word overlap) **and** an experience score of
0.75 or more (the resume would need a little over 4 years for this band: 0.9 × band score
+ 0.07 ≥ 0.75 needs a band score of at least 0.756, so at most 0.98 of a year under 5).

## Where text is cut

| What | Limit | Why |
|---|---|---|
| Requirements heading | a line of 60 chars or less (after stripping `: * # - •` and spaces) | a longer line is a sentence that happens to contain "requirements", not a heading |
| Requirements without a heading | the first 3,000 chars of the description | keeps the keyword search to the top of the posting, where requirements usually are |
| Requirements before embedding | 2,800 chars | the model reads at most 512 tokens, about 2,900 chars of job text; 2,800 lets it see almost all of a long section (at 1,200, 62% of sections were cut short) |
| Resume experience entry before embedding | 1,200 chars (title, description and bullets joined) | its own setting, so changing the requirements cut does not change the resume side |
| Description sentence for years | sentences over 400 chars skipped | long "sentences" are lists or boilerplate |
| Years read from the description | minimum ≤ 25, maximum ≤ 30 | "40 years" is usually a company's age, not a requirement |

## Which numbers to change for what

| You want | Change in `scoring.yaml` |
|---|---|
| More or fewer jobs scored at all | `shortlist.min_title_score` (0.40) |
| Stricter or looser tier A / B | the bars under `tiers` |
| Ranking inside a tier to lean on skills or on title | `weights` (must add up to 1) |
| Skills to count more than text similarity, or less | `requirements.keyword_weight` (0.7) |
| Older postings to fall less | `recency` (`full_days` 3, `half_at_days` 30, `old_score` 0.2) |
| Being under-qualified to hurt less | `experience.under_penalty_per_year` (0.25) |
| Jobs without a description to rank higher or lower | `requirements.no_description_score` (0.35; at 0.50 or more they could reach tier A) |
| A skill the dictionary misses | add it under `requirements.skills` |

Every run stores the config it used, so changing a number never changes old runs; the
next run uses the new values.
