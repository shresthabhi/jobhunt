# Stage 8: Intermediate Zoom Out Review

* **Target:** [docs/designs/scraper-hetzner-readiness.md](docs/designs/scraper-hetzner-readiness.md), the whole document (unchanged since Stage 5)
* **Reviewer:** `egm-zoom-out`, using `zoom-out-standard`
* **What the reviewer read:**
  * the design and the Stage 5–7 reports ([zoom_out_report.md](zoom_out_report.md), [comprehension_report.md](comprehension_report.md), [critic_report.md](critic_report.md))
  * `concepts_brief.md` and `brainstorm_backlog.md`
  * `launcher.py`, `scheduler.py`, `checkpoint.py`, `scrape.py` and `planner.py`, to check claims
* **Date:** 2026-12-08

## Verdict

**Not ready for implementation, but most of the fix is removing things, not adding them.**
* About 75 findings are open. Most come from two parts of the design: the HTTP control layer (Q3 and Phase 5), and the field-by-field comparison behind the detail skip (§2 and Phase 3).
* Simpler shapes, which the code already nearly supports, would clear about 20 findings at once.
* Several fixes proposed in Stages 5–7 would add machinery the problem doesn't need. They should be declined.

**Reopened decisions.** S1, S3, S4, S5 and S6 below go against decisions the author made while drafting: Q3, the two-runner layout from contradiction 6, Goal 7 and Q5. They are recommendations only. Nothing changes without the author's say.

---

## A. Simpler overall shapes

### S1. Blocker (scope): move the detail-fetch skip into its own design
* **Problem.**
  * The hosting goal doesn't depend on the skip:
    * disk is bounded by the cache cap and the Q7 file rules
    * memory, ports, auth and the process layout don't involve it
  * Yet Stage 7 blocker B1 sits inside the skip, and so do these findings:
    * C5 (Workday loses its skip)
    * C13/F11 (where skip settings live)
    * C14
    * C17
    * F12/I6 (URL normalisation)
    * F13 (gate bypass)
    * I2 (refresh)
    * Z3 (all 13 adapters at once)
  * While the skip is part of this design, the hosting work can't be approved until the skip's hardest problem is solved.
* **Change:**
  * Move Phase 3, plus Goals 2–3, CUJs 2–3, alternatives B1–B3 and the gate, into a follow-up design.
  * Leave Workday's existing `known_ids` skip untouched. That makes C5 disappear.
  * Keep the 72 h detail-cache lifetime until the skip ships.

### S2. Major (for the follow-up skip design): compare a stored listing signature
* **Problem.**
  * B1 is confirmed: the stored fields come from the detail page.
  * The fixes proposed for B1 and I6 add up to a normalisation subsystem: stored listing fields, a backfill, and a list of volatile query parameters.
* **Change:**
  * Add one nullable `jobs.listing_sig`: a hash of the listing's raw title, location and URL, exactly as the adapter saw them, written on every save.
  * SKIP only when the signature matches. If the stored signature is NULL, FETCH and fill it in.
  * There's no backfill, no normalisation and no parameter list. B1, I6/F12 and F15 disappear.
  * The cost: the reason only says "listing changed", not which field changed.
* **Decline:** I6's parameter list, and per-field `id_mismatch:<field>` reasons.

### S3. Blocker (shape): replace the runners' HTTP control servers with database coordination
* **What already exists** (verified in code):
  * `launcher.lane_busy` / `active_runs` decide busy state from the database plus heartbeats (`launcher.py:83-97`).
  * `checkpoint.is_alive` judges runs on other hosts by heartbeat (`checkpoint.py:80-92`).
  * `cancel` writes `cancelled` before it sends a signal (`launcher.py:193-213`).
  * The child's heartbeat updates the run row every 30 s (`scrape.py:258-264`).
* **What the design adds on top:**
  * two HTTP servers
  * a shared token
  * routing by host
  * a client with an embedded and a remote version of every function
  * conflicting settings
  * a 503 path
  * a separate scheduler container

  It also still leaves the race in C2 open.
* **Change (reopens Q3 and C8):**
  1. **Each worker runs the existing tick and recovery for its own lane** and launches child processes locally. There's no HTTP for scheduled runs, and no separate scheduler container: four containers instead of five.
  2. **Cancel is a database write.** The child's heartbeat sees `cancelled` within 30 s and exits cleanly.
  3. **A manual start is a pending `scrape_runs` row** inserted inside `BEGIN IMMEDIATE`. The API still replies right away (202 with the run ID, or 409). `slow-worker` picks the row up within 2–5 s. This is the lease row that closes C2. It's also the command table from C1 without its rejected drawback, because the reply is still immediate.
  4. **Each worker's tick process gets `oom_score_adj=-500`,** so the kernel prefers to kill Chromium.
* **Findings removed:** C2/F2, F17, C18/F21/F22, F24, the internal-token risk, the 503 path, the runner part of F10, and most of the 40a tests.
* **Fallback if Q3 stays:** at least remove the scheduler container, and read busy state from the database.

### S4. Major: drop Goal 7 (two uvicorn workers)
* **Problem:** there's one user, and `/jobs` takes 17 ms. Two workers duplicate the facets cache, add a verification step, and are what makes the scheduler split look mandatory.
* **Change:** run one worker. Move the scheduler out of the API container for memory isolation, not for Goal 7.

### S5. Major: defer Phase 2; mount `config.yaml` as the single source
* **Problem:**
  * Phase 2 adds environment-variable overrides and a 6-field dataclass that nothing on the server needs.
  * The real gap is that `config.yaml` isn't mounted into the runner containers (F11).
  * Q8 pulls the server's copy to the laptop, so it's unclear which copy is the source of truth (Z2).
* **Change:**
  * Mount `./config.yaml` read-only into every backend container. State that the server's copy is the source of truth.
  * Remove the environment-variable overrides.
  * Move Phase 2 to Future Improvements.

### S6. Major: an HttpOnly session cookie instead of a bearer token in `localStorage`
* **Problem:** the bearer design:
  * breaks attachment and CSV links (confirmed)
  * has a login check that accepts any token
  * keeps the token in `localStorage`
* **Change (keeps Q5's intent: checked inside FastAPI, testable):**
  * `POST /auth/login` checks the token in constant time and sets an HttpOnly, Secure, SameSite=Strict cookie.
  * `require_admin` accepts that cookie. `/feed` keeps its bearer token.
  * This fixes C3, F8, F9 and the `localStorage` risk, with no frontend download changes.

---

## B. Proposed fixes to decline or shrink

| Finding | Proposed fix | Recommendation |
|---|---|---|
| I1 | A browser token, and a soft 09:00 end driven by latency and cgroup memory | **Decline.** Measure slow-lane hours once and state the window rule instead |
| I2 | A rotating refresh slice with a budget | **Decline for now.** Q2 is an explicit author decision; revisit in the skip design |
| I3 / C1 | Quarantine for companies that keep running out of memory | **Shrink.** Correct the CUJ 4 and budget wording. Detect OOM kills on the host (`journalctl -k`, or the cgroup's `memory.events`). `MAX_AUTO_RESUMES` already limits the damage |
| I8 | Enforce the cache cap on every write | **Decline.** The nightly sweep from host cron plus the 80% alert is enough |
| C6 (ETag) | Keep expired 200 responses for revalidation | **Decline/defer.** State that the cap may delete files that haven't expired |
| C9 | Per-company summaries for the planner | **Shrink to a nit.** Limit `planner.py:92` to the last N days (confirmed: it loads every row) |
| C16 | Alternatives for every part of the Technical Plan | **Decline,** except one line for the cache cap |
| C12 | Restate and link every rejection | **Nit.** Fix only A1, B2 and D3 |
| I4 | Hetzner backups as an extra copy | **Optional nit.** Q8 is the author's decision; mention it once |
| I7 / C10 | Route manual scrapes by lane | **Decline** (with S3, manual scrapes go to `slow-worker`) |
| B2 fail-loud flag | `_get_browser` raises in the fast worker | **Keep.** One `uses_browser` check covering `render_list` and `next_click`; correct the count to 5 + 5 |

---

## C. Must fix before implementation, ranked

1. **Blocker: S1.** Move the skip into its own design. Until then, B1 blocks the whole document.
2. **Blocker: S3.** Settle how scrapes are controlled: database coordination, or Q3 trimmed. Close or accept the C2 race.
3. **Blocker: B2.** One `uses_browser` check, plus the fail-loud flag.
4. **Major: S6 / C3.** Downloads and export must work with auth on, and the login check must verify the token.
5. **Major: C4 / I5.** Fail closed in production, and alert on `auth == false`.
6. **Major: C8.** Cap manual concurrency on `slow-worker` at 2.
7. **Major: the window rule (C7/F4).**
   * No chunk starts after 09:00, and a running chunk finishes.
   * Recovery is limited to the window.
   * The 09:30 backup and sweep cope with a run that's still active.
   * Add one measured figure: how many hours the slow lane needs per night at concurrency 2.
8. **Major: correct how processes actually behave (F5/C1/item 32).**
   * Child processes die with their container.
   * An OOM kill usually hits Chromium, and the company fails.
   * Deploy outside the window, or stop the workers before migrating.
9. **Major: S4 + S5.** Drop Goal 7 and Phase 2; mount `config.yaml`.
10. **Major: F6.** Add a short "Current system" section: lane, chunk, run vs company run, heartbeat, recovery, `listing_only`.
11. **Nits:**
    * the "due for refresh" wording
    * the sweep contradiction (and run it from host cron)
    * the memory sum: 2.37 GB, not "about 3 GB"
    * the phase count (eight, 0–7)
    * merge the two Open Questions sections
    * build the frontend in a multi-stage Docker build
    * add a `localhost` Caddy site block for `alert.sh`
    * extend `/health` rather than adding `/healthz`
    * keep the existing `scheduler_enabled` setting
    * use function names instead of line numbers

## D. Scope

* The document mixes three designs:
  * hosting and operations
  * a data feature where correctness is critical (the skip)
  * a refactor (Phase 2)
* At 57 items and 8 phases, it's more than one review cycle can close.
* After S1, S4 and S5 it would contain:
  * Phase 0 (done)
  * Phase 1 (display and observability)
  * Phase 4 (disk)
  * a simplified Phase 5 (workers)
  * Phase 6 (cookie auth)
  * Phase 7 (deploy)

  That's about 35 items.
* The S2 design is ready to seed the follow-up skip design.

## Note for Stage 9

Stage 9 reviews whether the Detailed Implementation Plan (lines 726–1169) can be implemented as written. Phase 3 (the skip) and Phase 5 (control) are exactly the parts that S1 and S3 propose to move or replace, so a Stage 9 review now would spend much of its effort on text that may not survive.
