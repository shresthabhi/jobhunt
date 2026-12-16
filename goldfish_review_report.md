# Goldfish Annotated Review Report

Status: resolved (round 1 and round 2 complete: all Majors and nits applied)

**Target:** `docs/designs/job-matching.md` (Detailed Implementation Plan and the Technical Plan
sections it depends on)
**Source:** `implementation_readiness_report.md` (Stage 9, round 1)

## Decisions and edits

| # | Finding | Decision | Edit in the design |
|---|---|---|---|
| 1 | code-1-1 (Blocker): similar-titles pool | Author: include title-level years | File 8 step 7: pool = `stated` + `title_level` for every active job; only `description` years (1,334) are left out; lookup is one matrix product |
| 2 | impl-1-1: YAML bare values | Author: adjust the lists for YAML, don't paste them as they are | File 1: quoting rules (`"on"`, `"1"`, single-quoted regexes); the check names non-string entries |
| 3 | code-1-12: vec0 has no OR REPLACE | Author asked when deletion happens; answered | Technical Plan "When vectors are deleted": delete+insert inside `put` as a guard only; old vectors are not deleted in this phase. Checked: `INSERT OR IGNORE` also fails |
| 4 | code-1-4: stale requirement vectors | Accepted | Key = SHA-256 of the embedded text; `content_hash` no longer used |
| 5 | impl-1-8, code-1-2: zombie / pid reuse | Accepted | File 10 `is_alive(run)`: `Popen.poll()`, then `_pid_alive(pid, "jobhunt.matching")`; new file 10a changes `checkpoint._pid_alive` |
| 6 | impl-1-7, code-1-3: race | Accepted | File 10: `_lock` around all of `start()`; a pid-less run under 1 minute old counts as busy |
| 7 | code-1-6: file errors | Accepted | File 4: missing / bad YAML / empty / unreadable → `ConfigError` with key `file` |
| 8 | code-1-10: Docker | Accepted | New file 17a `docker-compose.yml`; `data/fastembed/` cache; file 17 updated |
| 9 | impl-1-5: degenerate inputs | Accepted, with a note in the design | File 8 step 1a (no titles → fail; no experience → keyword only) and step 2 (skip empty titles) |
| 10 | impl-1-6, code-1-5: slow lookup | Accepted | File 8 step 7: one `get`, one matrix product, top `neighbours`, `>= min_cosine`, median ignoring missing |
| 11 | impl-1-3, code-1-7: column types | Author: propose a model | File 11: three column tables (type, null rule, notes); UTC timestamps vs local `match_day`; 3-decimal rounding; `exp_source` values |
| 12 | impl-1-4: range checks | Accepted | File 4: full check list (exact key sets, 0–1 scores, `half_at_days > full_days`, positive counts, years, penalties, patterns with `re.IGNORECASE`) |
| 13 | impl-1-12, code-1-8: constants in code | Author: move them into `scoring.yaml` and comment the file | File 1: header comment explaining the approach; new keys `spelling_merges`, `drop_word_pattern`, `heading_max_chars`, `unknown_seniority_years`, `missing_min_years`, `experience.description.*` |
| 14 | code-1-9: 409 body shape | Accepted: plain sentence, like the scrape 409 | Technical Plan and file 13: `HTTPException(409, str(e))`; file 18: shared `api()` helper, no structured error fields |
| 15 | impl-1-2: no phases | Accepted | New "Build order" section: six phases, each with a check |
| 16 | impl-1-11, code-1-11: per-file docs | Accepted | File 27 split per module; new 27a lists the docs of modified files |
| 17 | impl-1-9: crash test | Accepted | Verification step 5: `kill -9` the match process, check `interrupted` without restart, measure stored vectors and the smaller embedding total |
| 18 | impl-1-10, style-1-7: missing checks | Author redefined "new" as first matched ever (stored table `match_first_seen`, Decision 3) | G6, CUJ 2, Overview, Technical Plan, file 8 steps 9–10, file 11 (fourth table), file 13 (`GET /resumes/{id}/new`), files 20–21, Alternatives M and N; verification steps 2, 3, 4, 6 tightened, new steps 7 (409s) and 8 (new across days) |

## Wording findings and nits (all applied)

| Finding | Edit |
|---|---|
| style-1-1 | Plan preamble cut to one sentence defining "the notebook" |
| style-1-2, style-1-4 | Fixed with items 9 and 1 |
| style-1-3 | "the resume's experience entries" (file 8 step 4), highest cosine over entries |
| style-1-5, style-N11, style-N12 | File 8 renumbered 0–9 to match the diagram; step 0 claims the run (`running`, `started_at`, exit if not `queued`); stage text for every step; skill lists defined; exception path moved out of the list |
| style-1-6, style-1-7, style-1-8 | Fixed with items 6, 18 and 17 |
| style-1-9 | File 26: `resume_profiles` section listed as added scope |
| impl-N2 | Model slug rule (file 6) |
| impl-N3, code-1-13 | `embeddings_db = REPO_ROOT / "data" / "embeddings.db"` |
| impl-N4 | 3-decimal rounding (file 8 step 7, file 11) |
| impl-N6, code-1-23 | `age_days` from `match_day`, clipped at 0 |
| impl-N7 | `reason` compares with `ok` runs only (item 6 edit) |
| impl-N8, code-1-14 | Logs in `data/logs/`, `*.log` already ignored, `str(id)` |
| impl-N10, impl-N12, impl-N13 | `resume_name`; 404 texts; 202 body; API never imports `vectors`/`fastembed` |
| impl-N11 | "New today" is its own day view, so no combined filter |
| impl-N14, code-1-20 | Version pins and direct `numpy` |
| impl-N15 | Migration-on-a-copy commands; `cd backend` for ruff |
| impl-N17, style-N1 | Heading patterns copied in full (item 2 edit) |
| code-1-15 | Own log file, SIGTERM handler → `failed` |
| code-1-16, code-1-17 | `page`/`page_size` (max 200), `Pager`, repeated `tier` keys |
| code-1-18 | `RemoteBadge` wraps `Badge` |
| code-1-19, style-N14 | Import alias; tick recovery only with `auto_resume` (glossed); start-up and status check cover the rest |
| code-1-21, code-1-22 | Resume title cores and experience entries embedded directly; skills found in the full text, only the cut text embedded |
| code-1-25 | `system-design.md` diagram and two later mentions |
| style-N2–N10, N13 | `ConfigError` named in the Technical Plan; "scores" defined in file 4; NaN sentence; seam heading named; crash wording; vec0 filtering reason; `experience_score` return type; vague size words replaced |


## Round 2 (re-review) and conclusion

The one allowed re-review ran on 2026-12-15 (`implementation_readiness_report.md`, round 2): no
Blockers, 12 Majors (M1–M12) and nits. The author concluded the review without resolving them.
They stay open and must be decided before or during implementation; the two confirmed on this
machine are M2 (apostrophes in the single-quoted heading pattern) and M12 (the notebook's saved
outputs come from mixed runs, so its counts are not a valid baseline).

After conclusion, at the author's request: M2 fixed (doubled apostrophes, one-line patterns) and
the notebook-number checks removed (M12, notebook part). M1, M3–M11 and the rest of M12 stay open.

## Round 2 Majors resolved (author: "resolve them")

| Item | Edit in the design |
|---|---|
| M1 SIGTERM | File 8 catches `BaseException` (`SystemExit`, `KeyboardInterrupt`), marks `failed` with `stopped (...)`, re-raises; file 9 lists exit codes 0 / 0 (skipped) / 1 / 143 |
| M2 YAML apostrophes | Done earlier (doubled `''`, one-line patterns) |
| M3 empty requirements | File 8 step 4: no embed, `req_embedding` null, keyword score or 0; column note widened |
| M4 polling | File 20 polls `GET /matches/{active_run_id}`, opens the run page on 202; file 21 polls its run and loads results on `ok`; `active_run_id` added to `GET /resumes/{id}/matches` |
| M5 new-today API | `days[].new_today` from `match_first_seen`; `getNewOnDay` + `MatchNewItem`; `/new` requires `day`, order and filters stated; `new` accepts only `run` (else 400) |
| M6 config refresh, errors | Config status re-fetched on load, window focus and after each POST; POST errors under the button; `errorText` strips only the first `": "` |
| M7 progress total | `total` = keys missing from the store; `0/0` shown when nothing is missing |
| M8 patterns in code | New keys `bracket_pattern`, `token_pattern`, `heading_strip_chars`, `alias_boundary_chars`, `sentence_split_pattern` with checks; empty-core fallback kept in code as behaviour; `years_from_description` takes its config |
| M9 consistency | One `config_change` rule in G4, Technical Plan and file 10; error path `title.noise_words[12]`; keyword null = fewer than `min_skill_count`; `exp_score` uses `neutral_score`; first source that yields wins; GET run uses `is_alive(run)` |
| M10 docs | 27a adds four index pages; file 30 adds env vars, Docker and dependencies |
| M11 crash test | Step 5.0 moves `embeddings.db` aside so there is real work; `N` noted and compared; vec0 table counted through the store |
| M12 checks | Notebook numbers removed (earlier); phase 2 expected values from the config; phase 3 uses `launcher.start`; phase 4 uses file 13's six endpoints plus 404/400/409; phase 6 check; WAL-safe `.backup` copies; step 8 restart on the copy and restore; file 28 says six endpoints |

## Round 2 nits applied

`spelling_merges` is an ordered list of pairs and `body` stores the dict (impl-2-14); alias
collisions are rejected (checked: the notebook's 89 skills have none) and resume skills map to an
existing alias; rounding of every score, including `title_score` before shortlisting
(impl-2-15, style-2-19); experience entry text format (impl-2-16); `candidate_years` inputs
(style-2-32); `queued` in the 409 sentence (impl-2-18); `"No such resume"` (code-2-7);
`_procs` wording (code-2-9); one backend per database (code-2-10); `Card`/`Stat` moved to
`ui.tsx` (code-2-13); case-sensitivity, mapping/list naming, `version` bullet, `sort_date` is a
`Date`, column notes, cascade note, `system-design.md` sections, "files 3–10 (not 10a)"
(style-2-20 to 2-34). The rest were already covered by the Major fixes.
