# Workflow 4: job matching, from resume upload to the daily list

**In short:** you upload a resume (stored as a file, nothing else happens). You click
**Extract content**: one LLM call reads it into structured facts plus the model's own judgement
(seniority, target roles), and Python works out years of experience from the dates. You click
**Find matching jobs**: a separate process scores every active job against that resume with
fixed rules and a small local embedding model (no LLM), stores the ranking, and remembers which
jobs it has shown you before, so each day's run can tell you what is **new**.

> **"Daily" is not automatic.** Nothing starts a match run on a schedule. A day's result is
> simply the latest successful run you started that day; "new today" is worked out from every
> earlier run. Scrapes keep adding jobs during the day, so run a match after the day's scraping
> to see the newest jobs.

---

## View A: the process in plain language

```mermaid
flowchart TD
    U["<b>1. Upload</b><br/>drop a PDF / TXT / MD (max 10 MB) on the Resumes page.<br/>'Mark as test resume' is on by default.<br/>The file is saved; status: not extracted"] --> X
    X["<b>2. Extract content</b> (button, ~20–50 s)<br/>the file goes to the LLM, which returns<br/>• facts: exactly what the resume says<br/>• inferred: seniority, target roles (core / adjacent / stretch), strengths<br/>Python then computes years of experience, skill years, graduation"] --> XC{"worked?"}
    XC -->|no| XF["status failed, reason shown;<br/>click Extract again"]
    XC -->|yes| M
    M["<b>3. Find matching jobs</b> (button)<br/>checks scoring.yaml is valid and no other match is running,<br/>then starts a match process and opens its page"] --> S
    S["<b>4. Score every active job</b> (seconds to minutes)<br/>a. title: how close is the job title to your titles?<br/>b. shortlist: drop jobs whose title is too far off<br/>c. requirements: skills named + text similarity to your experience<br/>d. recency: how old is the posting?<br/>e. experience: does your years fit the job's band?<br/>f. tier A / B / C and a score to sort by"] --> N
    N["<b>5. Mark what is new</b><br/>a job is new for this resume the first time any run<br/>puts it in tier A or B, and never again"] --> SV
    SV["<b>6. Save everything at once</b><br/>results, first matches, counts → status ok"] --> V
    V["<b>7. Read the results</b><br/>'This run': tiers A/B (C on request), new-in-run, remote only<br/>'New today': every job first matched today<br/>Download CSV of the current view"]
    V -.next day: click again.-> M
```

The scoring rules and their numbers are drawn step by step in
[scoring-flow.md](../scoring-flow.md). The titles a resume is matched as are its model-inferred
target roles (core, adjacent, stretch, each weighted) plus its past job titles (the most recent
weighted more; internships left out).

Two exceptions since 2026-12-25: jobs of paused companies (`adapters/paused.yaml`) are left out of
the run, and a job stored without a description gets a fixed requirements score instead of 0
(see [edge cases](5-edge-cases.md#job-matching-workflow-4)).

File-level detail: [api/resumes.py](../code/backend/jobhunt/api/resumes.md), the
[resume/ package](../code/backend/jobhunt/resume/README.md) (schema, the LLM call, computed years),
[api/matches.py](../code/backend/jobhunt/api/matches.md) and the
[matching/ package](../code/backend/jobhunt/matching/README.md).

---

## View B: which file calls which (frontend ↔ API ↔ match process)

```mermaid
flowchart TD
    subgraph browser["Browser: admin console"]
        RES["pages/Resumes.tsx<br/>Uploader, ResumeList, profile, Matches card"]
        MR["pages/MatchRun.tsx<br/>/resumes/:id/matches/:runId"]
        LR["lib/resume.ts uploadResume()<br/>fetch POST /api/resumes (multipart)"]
        LM["lib/matches.ts<br/>startMatch, getMatchDays, getMatchRun,<br/>getScoringConfig, getMatchResults, getNewOnDay,<br/>matchResultsCsvUrl, newOnDayCsvUrl"]
        LA["lib/api.ts api() / send()"]
        RES --> LR
        RES --> LA
        RES --> LM
        MR --> LM
        LM --> LA
    end

    LR -->|"POST /resumes"| RAPI
    LA -->|"POST /resumes/{id}/extract<br/>GET /resumes, GET /resumes/{id} (3 s while extracting)<br/>PATCH /resumes/{id}"| RAPI
    LA -->|"GET /scoring-config<br/>POST /resumes/{id}/matches<br/>GET /resumes/{id}/matches<br/>GET /matches/{id} (2 s while queued/running)<br/>GET /matches/{id}/results, GET /resumes/{id}/new"| MAPI
    MR -->|"plain link: …/results.csv, …/new.csv"| MAPI

    subgraph apiproc["API process"]
        RAPI["api/resumes.py<br/>upload_resume, extract_resume, list, get, file, patch"]
        EXT["resume/extract.py extract()<br/>pydantic-ai Agent, JOBHUNT_RESUME_MODEL"]
        SCH["resume/schema.py ParsedResume<br/>(facts + inferred), SCHEMA_VERSION"]
        CMP["resume/compute.py compute()"]
        MAPI["api/matches.py<br/>start_match, match_days, run_detail,<br/>match_results(.csv), new_on_day(.csv)"]
        CFG["matching/config.py load_config()<br/>strict check of scoring.yaml"]
        ML["matching/launcher.py<br/>start(), check(), active_run(), recover()"]
        RAPI --> EXT --> SCH
        RAPI --> CMP
        MAPI --> CFG
        MAPI --> ML
        ML --> CFG
    end
    EXT ==>|"HTTPS: the file + instructions<br/>(the only time a resume leaves the machine)"| LLM(("LLM provider<br/>google:gemini-3.5-flash"))

    ML ==>|"spawn: python -m jobhunt.matching --run ID<br/>(own OS session; output → data/logs/match-ID.log)"| MAIN

    subgraph child["Match process"]
        MAIN["matching/__main__.py"] --> RUN["matching/run.py execute()<br/>steps 0–9"]
        RUN --> TXT["matching/text.py<br/>normalize_title, requirements_text, SkillMatcher"]
        RUN --> SC["matching/scores.py<br/>resume_titles, title_scores, keyword_score,<br/>band_score, tier, weighted"]
        RUN --> VEC["matching/vectors.py<br/>FastEmbedEmbedder, SqliteVecStore"]
        RUN --> CFG2["matching/config.py config_from_body()"]
    end
```

Two different patterns, on purpose:

| | Extract | Match |
|---|---|---|
| Runs in | the API request itself (`async`, the browser waits ~20–50 s) | a separate process; the request returns **202** at once |
| Why | one network call, mostly waiting | minutes of CPU work embedding thousands of texts |
| Progress | `status = extracting`; the page polls `GET /resumes/{id}` every 3 s | `match_runs.stage`, e.g. `embedding titles 640/26425`; polled every 2 s |
| Two at once | allowed | refused with 409: one match at a time, for any resume |
| If it dies | row stays `extracting` until you extract again | marked `failed`, error `interrupted`, at API start-up, on the minute tick, or when the page reads it; never restarted on its own |

---

## View C: data handed over and where it is stored

```mermaid
flowchart LR
    FILE(("your resume file")) -->|"bytes"| UP["POST /resumes"]
    UP -->|"saved once, named by SHA-256"| RF[/"data/resumes/sha256.pdf"/]
    UP -->|"filename, sha256, file_path, media_type,<br/>is_test, status = uploaded"| RP[("resume_profiles")]

    RF -->|"bytes"| EX["POST /resumes/{id}/extract"]
    EX <-->|"file → JSON matching the schema"| LLM(("LLM"))
    EX -->|"parsed = {facts, inferred}<br/>computed = {years_experience, skill_years, …}<br/>model, schema_version, tokens, cost_usd,<br/>duration_s, extracted_at, status = ok"| RP

    YAML[/"scoring.yaml"/] -->|"checked, canonical JSON, SHA-256"| ST["POST /resumes/{id}/matches"]
    ST -->|"new config only: body + raw text"| MC[("match_configs")]
    ST -->|"status = queued, match_day, reason,<br/>config_hash, pid, resume_extracted_at"| MRN[("match_runs")]

    RP -->|"parsed + computed"| CH["match process"]
    MC -->|"the config the run was created with"| CH
    JOBS[("jobs<br/>active only")] -->|"titles, dates, stated years;<br/>descriptions for the shortlist only"| CH
    CH <-->|"title vectors keyed by core title;<br/>requirements vectors keyed by SHA-256 of the text"| EMB[("data/embeddings.db<br/>sqlite-vec, separate file")]
    MFS[("match_first_seen")] -->|"jobs already matched before"| CH
    CH -->|"stage text, active_jobs, shortlisted<br/>(committed as it goes)"| MRN
    CH -->|"step 9, one transaction:<br/>one row per shortlisted job"| MRS[("match_results")]
    CH -->|"step 9: first-ever A/B matches"| MFS
    CH -->|"step 9: tier counts, new counts, status = ok"| MRN
    CH -->|"log"| LOG[/"data/logs/match-ID.log"/]

    MRS & JOBS -->|"joined when read"| VIEW["Match run page,<br/>results.csv / new.csv"]
    MFS -->|"New today = rows with first_matched_on = day"| VIEW
```

| Data | Stored in | Written when | Notes |
|---|---|---|---|
| The file | `data/resumes/{sha256}.{ext}` | Upload | Uploading the same file again makes a new row but reuses the file |
| Resume row | `resume_profiles` | Upload; extract (replaces the previous result) | `parsed.facts` = as written; `parsed.inferred` = the model's judgement; `computed` = Python, from the dates |
| Config used | `match_configs` (one row per distinct config) | Starting a run with a config not seen before | The run uses this stored copy even if you edit `scoring.yaml` while it runs |
| Run | `match_runs` | Start (queued), each stage, end (ok/failed) | `match_day` = the local date the run was created |
| Vectors | `data/embeddings.db` | During runs, in batches of 64 | Shared by every run and every resume; safe to delete (the next run embeds again) |
| Results | `match_results` | Only at the end of an `ok` run | One row per shortlisted job; job fields are joined from `jobs` when read, not copied |
| First matches | `match_first_seen` | Same transaction | One row per resume and job, never updated: this is what "new" means |
| Log | `data/logs/match-{id}.log` | While the process runs | First place to look when a run fails |

---

## A worked example: one resume over two days

Resume #8 (a test resume; its content is not reproduced here), with about 58,000 active jobs:

| | Run 9 | Run 11 |
|---|---|---|
| Started | 2026-12-20, by clicking "Find matching jobs" | 2026-12-21, clicked again the next day |
| `match_day`, `reason` | 2026-12-20, `manual` | 2026-12-21, `manual` (same config as before) |
| Active jobs loaded | 58,411 | 57,960 |
| Shortlisted (title score above the bar) | 5,445 | 5,402 |
| Tier A / B / C | 308 / 1,030 / 4,107 | 299 / 1,028 / 4,075 |
| New in run = new in day | **1,338** (every A/B job: the first run for this resume) | **27** |
| Time | about 18 minutes | about 18 seconds |

How to read it:

1. **Run 9** was the resume's first run, so every one of its 1,338 tier A and B jobs got a
   `match_first_seen` row with `first_matched_on = 2026-12-20`. All of them are "new".
2. **Run 11**, a day later, found 1,327 A/B jobs. 1,300 of them already had a
   `match_first_seen` row, so only **27** are new: jobs scraped since, or jobs whose score rose
   into tier B. Its "New today" view lists exactly those 27.
3. Most of the time difference is embedding. Run 9 had to embed requirement texts for thousands
   of shortlisted jobs; those vectors were stored in `data/embeddings.db`, so run 11 only
   embedded the few texts it had not seen.
4. Had you clicked again later on 2026-12-21, that run would become the day's result (latest
   `ok` run), and "New today" would still show the 27 from run 11 plus anything new in the
   later run, because it reads `match_first_seen`, not one run.
5. If you edit `scoring.yaml` and run again the same day, the run's reason is `config_change`
   and a new `match_configs` row is stored.

---

## Step by step: what each click does

| Click | Request | What the backend does | What changes |
|---|---|---|---|
| Drop a file | `POST /resumes` (multipart `file`, `is_test`) | Checks the extension (PDF, TXT, MD), not empty, ≤ 10 MB. Hashes it; writes `data/resumes/{sha}{ext}` if new | New `resume_profiles` row, `status = uploaded` |
| Extract content | `POST /resumes/{id}/extract` | Sets `extracting` and commits; sends the file to the model in `JOBHUNT_RESUME_MODEL` with instructions (facts as written, never invented; inferred as a recruiter); validates the reply against `ParsedResume` (retries twice); runs `compute()` | `parsed`, `computed`, model, tokens, cost, `status = ok`; or `failed` with the error |
| Test toggle | `PATCH /resumes/{id}` | Sets `is_test` | `resume_profiles.is_test` |
| Find matching jobs | `POST /resumes/{id}/matches` | 404 if no resume; **409** "Extract the resume first" unless `status = ok`; **400** if `scoring.yaml` fails its check; **409** if any match is running. Otherwise stores the config, inserts a `queued` run, spawns the process | New `match_runs` row (and maybe `match_configs`) |
| (automatic) | `GET /matches/{id}` every 2 s | Checks the process is alive, returns status and stage | Nothing, unless the process died → `failed` |
| This run / New today, tiers, remote | `GET /matches/{id}/results?tier=A&tier=B…`, `GET /resumes/{id}/new?day=…` | Pages of 100, ordered by tier then score | Nothing |
| Download CSV | `GET /matches/{id}/results.csv?…` or `/resumes/{id}/new.csv?day=…` | Same query, every row, streamed | Nothing |
