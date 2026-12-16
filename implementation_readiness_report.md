# Implementation readiness report: job-matching design

*   **Target**: `docs/designs/job-matching.md`, Detailed Implementation Plan (lines 541–1309)
*   **Stage**: 9 (Implementation Readiness Test), **round 2** (the one re-audit allowed).
    Round 1's 18 findings and their resolutions are in `goldfish_review_report.md`.
*   **Reviewers**: `egm-implementation-readiness`, `egm-codebase-details`, `egm-style`, each in a
    fresh context with the same seven context files. All completed.
*   **Verdict**: **Not ready, but close.** No Blockers. 12 Majors after merging duplicates, all
    gaps an implementer would have to decide or checks that cannot pass or fail; none
    questions the architecture. Round 1's fixes held: the codebase reviewer verified every
    claim about existing code (migration head, settings pattern, `_pid_alive`, SIGTERM exit,
    launcher, 409 style, `PRAGMA foreign_keys`, `page_size` 200, `api()`, `Badge`, `Pager`,
    Docker, `.gitignore`).

Checked on this machine after the review:

*   **impl-2-8 confirmed.** The notebook's `REQ_HEADING` contains `what you('ll| will)?` and
    `what we('re| are)?`; in single-quoted YAML the apostrophes end the string.
*   **code-2-5 / code-2-6 confirmed.** The notebook's saved outputs are from mixed runs: a later
    cell sets `RESUME_ID = 4`; the pool counts it prints are stated 28,910, description 1,346,
    title level 10,314 (the design quotes 28,810 / 1,334 / 10,270), and the saved shortlist is
    2,589, not the 2,242 behind "A 14, B 82, C 2,146".

--------------------------------------------------------------------------------

## 🟡 Major

### Would fail or misbehave as written

| ID | Lines | Finding | Suggested fix |
|---|---|---|---|
| M1 (code-2-1, impl-2-9, style-2-17, style-2-18) | 855–865 | SIGTERM exits with `sys.exit(143)`, which raises `SystemExit`; "on any exception" (`except Exception`) does not catch it, so a stopped run stays `running` until recovery. Exit codes contradict (0/1 vs 143; step-0 skip unstated). | File 8 catches `BaseException`: roll back, mark `failed` (error `stopped (SIGTERM)` for `SystemExit`), re-raise. Exit codes: ok 0, failed 1, SIGTERM 143, not `queued` 0. |
| M2 (impl-2-8) | 602, 641 | Single-quoted YAML patterns break on the heading pattern's apostrophes; the notebook builds it from several joined strings. Phase 1 check fails. | Double apostrophes inside single quotes (`what you(''ll| will)?`); join the notebook's parts into one line with nothing between them. |
| M3 (impl-2-7) | 722–724, 805–818, 971–973 | A job with no description gives empty requirements text, which would be embedded (`sha256("")`), giving a meaningless `req_embedding`. | Empty text after `strip()`: do not embed; `req_embedding` null; `req_score` = keyword score or 0. Widen the column note. |

### Missing decisions

| ID | Lines | Finding | Suggested fix |
|---|---|---|---|
| M4 (impl-2-3) | 1110–1133, 1275–1277 | Polling not specified: the run page does not say it polls; the card does not say which endpoint. Only `GET /matches/{run_id}` runs the dead-process check, so polling the list leaves a killed run `running` on screen. | Run page polls `GET /matches/{run_id}` every 2 s while `queued`/`running`, loads results once on `ok`. Card polls `GET /matches/{active_run_id}`. POST then opens the run page. |
| M5 (impl-2-4, impl-2-19, style-2-10) | 1028–1045, 1095–1130 | The day's "new today" count has no API field; `matches.ts` has no call for `GET /resumes/{id}/new`; `new=` values, `/new`'s sort, and which filters apply in the "New today" view are unstated. | `days[].new_today` (count from `match_first_seen`); `getNewOnDay()` + `MatchNewItem` in file 18; `new` accepts only `run` (else 400); `/new` requires `day`, sorted tier then score; in the view only "Remote only" applies. |
| M6 (impl-2-5, impl-2-17, style-2-4) | 1097–1116, 1266–1269 | When `GET /scoring-config` is re-fetched is unstated, so step 4 ("fix it and run") can stay blocked; where a POST error shows is unstated; "text after `": "`" is ambiguous because the detail itself contains `": "`. | Re-fetch on window focus and after each POST; show POST errors under the button; strip only the first `": "` (the status prefix). |
| M7 (impl-2-2, style-2-11) | 731–734, 805, 1281–1282 | `progress(done, total)`: is `total` all keys or only missing ones? If all, step 5's "smaller N" can never pass. | `total` = keys missing from the store; with none missing the stage still shows `embedding requirements 0/0`. |
| M8 (code-2-4) | 551–552, 583–629, 714–721 | Patterns still in code despite "nothing tunable stays in code": bracket stripping, word tokenizer, empty-core fallback, sentence splitter, heading strip characters, alias boundary. | Add keys (`title.bracket_pattern`, `title.token_pattern`, `experience.description.sentence_split`, `requirements.heading_strip_chars`, `requirements.alias_boundary`) with checks, or list them as fixed in code. |
| M9 (style-2-1, impl-2-20, style-2-5, style-2-6, style-2-7, style-2-8, style-2-9) | 245, 643–700, 791–792, 823–824, 881, 972–976, 1033–1035 | Places that say the same thing differently: `config_change` rule (any run vs `ok` run); error path format (`.12` vs `[12]`); keyword null means "fewer than `min_skill_count`", not "no skill"; `exp_score` hard-codes 0.7 instead of `neutral_score`; experience sources: first that yields wins, else `unknown`; `GET /matches/{run_id}` should use `is_alive(run)`. | Make each one statement, used everywhere. |
| M10 (code-2-2, code-2-3) | 1174–1212 | Docs left stale: package/folder index pages (`docs/code/backend/jobhunt/README.md`, `docs/code/frontend/README.md`, `docs/code/backend/alembic/README.md`, `docs/README.md`) and the env-var, Docker and dependency sections of `docs/code/root-files.md`. | Add them to 27a and file 30. |

### Verification

| ID | Lines | Finding | Suggested fix |
|---|---|---|---|
| M11 (impl-2-1, style-2-35) | 1270–1282 | Crash test runs after steps 1–4, so every requirement is already embedded: no window to kill, and the counts pass trivially. | Before 5.1, drop the `vec_requirements_bge_small_en_v1_5` table (or delete `embeddings.db`). |
| M12 (impl-2-6, style-2-13, code-2-5, code-2-6, impl-2-11, code-2-12, style-2-12, impl-2-13, style-2-2, style-2-3, impl-2-21, style-2-14, code-2-11, impl-2-12, style-2-15) | 1216–1303 | Checks that depend on live data or cannot run: named companies in tier A change with each scrape; the notebook baseline comes from mixed runs; phase 3's hand-inserted run fails its config foreign key; phase 4 points at doc file 28 (written in phase 6, says five endpoints, there are six); step 8 does not say to restart the backend on the copy or how to copy a WAL database; phase 2 "a handful by hand" has no expected result. | Data-independent checks (tier A non-empty, every A row meets the A bars, `tier_a+tier_b+tier_c = shortlisted`); notebook comparison "record only"; phase 3 calls `launcher.start(session, 1)`; phase 4 uses file 13; step 8: `sqlite3 data/jobhunt.db ".backup /tmp/jobhunt-copy.db"`, restart with the variable, restore afterwards; phase 2 named expected values. |

--------------------------------------------------------------------------------

## Resolved after conclusion

*   **M2 fixed** (author request): file 1 now says apostrophes inside single-quoted patterns are
    doubled (`what you(''ll| will)?`, checked: YAML reads it back as one apostrophe and the
    pattern matches "What You'll Bring"), and multi-part notebook patterns become one line with
    no block scalar.
*   **M12, notebook part** (author decision: no checks against notebook numbers): end-to-end
    step 2 and the phase 3 check now test consistency with the run's config (tier sums, every
    row meets its tier's bars, scores in 0–1, `score` = weighted sum); the notebook's pool counts
    were removed from file 8. The rest of M12 (phase 3 hand insert, phase 4 reference, step 8
    copy and restart, phase 2 expected values) stays open.

## 🟢 Nits

*   **impl-2-10, style-2-32**: `years_from_description(text, cfg.experience.description)`; define `inferred` in `candidate_years`.
*   **impl-2-14**: canonical JSON sorts keys, so `spelling_merges` order and alias collisions change after the round trip: make `spelling_merges` a list of pairs, reject colliding aliases; `body` stores the dict.
*   **impl-2-15, style-2-19**: round `title_score` before shortlisting; round every stored float to 3.
*   **impl-2-16**: experience entry text format `"{title}. {description} {bullets}"`, all entries including internships.
*   **impl-2-18, style-2-30**: 409 sentence shows `queued` when `stage` is null.
*   **code-2-7**: reuse `"No such resume"` (api/resumes.py).
*   **code-2-8**: MatchRun parses its own URL query (`lib/filters.ts` keys are Jobs-only).
*   **code-2-9**: `_procs` "same pattern, different key".
*   **code-2-10**: no host check on `pid`; state that Docker and a local backend must not share `data/jobhunt.db`, or add `host`.
*   **code-2-13**: move `Card` and `Stat` from Resumes.tsx to ui.tsx, or copy them.
*   **style-2-16**: phase 6 has no check.
*   **style-2-20, 2-21, 2-22, 2-23, 2-24, 2-25, 2-26, 2-27, 2-28, 2-29, 2-31, 2-33, 2-34, 2-36**: column note wording (`created_at`, count steps), "patterns" vs aliases, mapping/list naming, `version` bullet, `sort_date` timezone and `recency_score` column, dated pool counts, split the `/new` sentence, paging defaults and `recency_score` sort, `result_run_id` null and `RunSummary` fields, "files 3–10 (not 10a)", `match_first_seen` in the cascade note, name the `system-design.md` sections, name the run in step 8.4.

--------------------------------------------------------------------------------

## Failed reviewers

None.
