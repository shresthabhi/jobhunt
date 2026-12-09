# Stage 7: Critic Review (round 1)

* **Target:** [docs/designs/scraper-hetzner-readiness.md](docs/designs/scraper-hetzner-readiness.md), FeatureRange lines 1–725
* **Context given to reviewers:** `concepts_brief.md`, `brainstorm_backlog.md`, read access to the code
* **Reviewers, all completed:**

  | Reviewer | Standard | Blockers | Majors | Nits |
  |---|---|---|---|---|
  | `egm-design` | `feature-spec-standard` | 2 | 15 | 8 |
  | `egm-structural` | `feature-spec-standard` | 0 | 9 | 7 |
  | `egm-style` | (persona only) | 0 | 16 | 18 |

* **Date:** 2026-12-08

**Verdict: not approvable in round 1.** Two blockers were confirmed against the code. Many majors repeat findings from Stages 5 and 6, which raises confidence in them.

## Checks done by the review lead

| Finding | Check | Result |
|---|---|---|
| B1: stored fields come from the detail page | `workday.py:395-397` builds `location_raw` from the detail page's `location` + `additionalLocations`, and uses the listing's `locationsText` only as a fallback | **Confirmed.** 282 of 5,662 Workday jobs hold multi-location values that a listing summary like "2 Locations" can't match |
| B2: `next_click` launches Chromium | `html_cards.py:162-165` calls `GenericBrowserAdapter()._click_through` when `paging.next_click` is set | **Confirmed.** `next_click` is set in moglix, pratilipi, sify-technologies, valuelabs (and jio-platforms). `render_list: true` is set in 6 files, of which servicenow is a browser config, so it's **5** `html_cards` companies, not 7 |
| M3: bearer auth breaks plain links | `JobDetail.tsx:123` (attachments) and `Jobs.tsx:104` (`/api/export`) are plain `<a href>` | **Confirmed** |

---

## Blockers

### B1. The `id_mismatch` check compares listing values with stored values taken from the detail page (design)
* **Where:** lines 93, 346, 350–361, 380–387.
* **Problem:**
  * `known` holds the stored `role_title`, `location_raw` and `source_url`. Those are written after the detail fetch, so they are formatted differently from the listing.
  * Every multi-location Workday job, and any adapter whose title or location is formatted differently in the two places, returns `id_mismatch` on every run.
* **Effect:**
  * The skip saves little.
  * `run_errors` fills with false collisions, so real ones are hidden.
  * Anyone who loosens the comparison to stop the noise disables the safety net.
* **Fix:**
  * Store the listing-time fields, or a hash of them, when saving a job, and compare against those.
  * Fill them in for existing rows from the first listing seen.
  * Add a gate test: a second pass over the same fixture must return SKIP for every job.

### B2. Browser routing misses `html_cards` companies that page with `next_click` (design)
* **Where:** lines 164, 297, 311, 445.
* **Problem:**
  * The rule "`generic_browser` + `render_list`" leaves out 4 `html_cards` companies that launch Chromium through `next_click`.
  * They could land in `fast-runner`: 512 MB, the default 64 MB `/dev/shm`, 8 companies at a time.
  * The "7" in the design is really 5.
* **Fix:**
  * Add one `uses_browser(company)` check on the adapter, covering `generic_browser`, `render_list` and `next_click`, and have the planner use it.
  * In `fast-runner`, set an environment flag that makes `_get_browser` raise, so a routing mistake fails loudly.
  * Recount the companies.

---

## Majors (deduplicated across reviewers)

### Substance

| ID | Finding | Raised by (also in) |
|---|---|---|
| **C1** | **What happens on an out-of-memory kill is wrong, and can't be detected.** The kernel usually kills Chromium, not the scrape process. `_get_browser` reconnects, so companies fail ("Target closed") rather than the run being resumed. `docker stats` and `OOMKilled` only see PID 1, so the two-week check and the 1.2 GB trigger have no data. A child that keeps getting killed hits `MAX_AUTO_RESUMES = 5`. **Fix:** rewrite CUJ 4; read `oom_kill` from the cgroup's `memory.events` into `/healthz` and alerts; quarantine a company that keeps getting killed. | design M1, style M4 (Stage 5 I3, Stage 6 F5) |
| **C2** | **The lane race that C2 was rejected for is still there.** The `scrape_runs` row is created by the child after `Popen`, so in that window neither runner sees the other's run. **Fix:** insert a run or lease row inside `BEGIN IMMEDIATE` before spawning, or accept the risk and rewrite C2's rationale. | design M2 (Stage 6 F2) |
| **C3** | **Bearer auth breaks attachment and CSV export links** (confirmed). **Fix:** fetch-then-blob downloads, signed short-lived URLs, or an HttpOnly session cookie. Add both flows to the CUJs. | design M3 (Stage 6 F9) |
| **C4** | **Auth fails open, and nothing alerts on it.** **Fix:** refuse to start without the tokens unless `JOBHUNT_AUTH_DISABLED=1` is set; apply the same rule to the internal and feed tokens; alert on `auth == false`. Goal 6's wording ("binds to localhost") also contradicts the layout. | design M4, style M6/M7 (Stage 5 I5) |
| **C5** | **The transition for Workday's existing skip is undefined.** It becomes off by default, which brings back full detail fetches and 429s. | design M5 (Stage 6 F1) |
| **C6** | **The cache sweep contradicts itself.** The size cap deletes files that haven't expired. 72 h of cache probably doesn't fit in 1 GB before the skip is on. Expired 200 responses are reused for `If-None-Match` (304) checks, which deleting them throws away. **Fix:** measure the 72 h size; make the cap an explicit policy, or defer it; decide on keeping the ETag responses. | design M6, style M14 (Stage 5 Z6/I8, Stage 6 F3) |
| **C7** | **Slow-lane capacity isn't quantified, and the window isn't enforced.** Concurrency 2 halves capacity, with no numbers showing the nightly demand fits. A chunk started at 08:59 runs on, and recovery resumes runs during the day. **Fix:** measure slow-lane company-hours; define what happens at window end; limit recovery to the window. | design M7 (Stage 5 I1, Stage 6 F4) |
| **C8** | **Manual scrapes aren't in `slow-runner`'s budget.** `launcher.start` defaults to concurrency 8. **Fix:** cap manual concurrency at 2–4. | design M8 (Stage 6 F7) |
| **C9** | **The scheduler's 256 MB limit vs the planner.** The planner loads every `company_runs` row each tick, and that table grows without limit. **Fix:** limit the planner to recent runs, or keep per-company summaries. | design M9 |
| **C10** | **Gaps in the deploy runbook.** The migration runs while old containers are writing; restoring `pre-deploy.db` loses newer data silently; there's no `docker image prune`; Node is needed on the host. **Fix:** stop the runners before migrating, prune images, build the frontend somewhere else. | design M10, style rollback-order (Stage 5 Z9, Stage 6 F5) |
| **C11** | **There's no Risks & Mitigations section.** Risks are scattered or missing (SQLite write contention, token in `localStorage`, one shared internal token, no restore test, no alert when `/healthz` itself is down). **Fix:** add a table with Risk, Failure mode, Mitigation and Accepted?; add a restore drill and a "healthz unreachable" alert. | design M11, structural M1 |
| **C12** | **Alternatives say "Rejected by author" without the trade-off or a link.** **Fix:** state the deciding trade-off, and link the brief or backlog section. | design M12, structural M2 |
| **C13** | **Turning the skip off for one company needs a deploy.** Per-company configs are built into the image; environment overrides need a restart. **Fix:** add a `config.yaml` deny-list; correct line 706. | design M13 (Stage 6 F11) |
| **C14** | **`listing_dup` is fetched but not reported,** and storage keeps the first job with that ID. **Fix:** log and count it like `id_mismatch`; say which job wins. | design M14 |
| **C15** | **The 200 ms target isn't backed for Hetzner.** The timings are from the laptop, and there are no CPU priorities. **Fix:** add `cpus`/`cpu_shares` for the runners, and state the vCPU count the target assumes. | design M15 |
| **C16** | **Some parts of the Technical Plan have no alternatives:** the cache sweep and lifetimes, an ETag table, dropping the listing cache, the config approach, moving `filters:`. | structural M3 |
| **C17** | **The skip's safety is claimed absolutely** (line 17, "can't attach the wrong description"). **Fix:** calibrate to what the comparison actually guarantees. | style M1 |
| **C18** | **The two settings that choose how scrapes are controlled conflict.** `JOBHUNT_CONTROL_URL=embedded` vs the runner URLs; it's unclear which switch decides. **Fix:** name one. | style M15 (Stage 6 F21/F22) |
| **C19** | **`generic_browser` is described two ways** (per company vs never); state that it's enforced in code. | style M13 (Stage 6 F16) |
| **C20** | **The facets-cache claims are absolute** ("changes exactly when", "can't go out of date"). **Fix:** calibrate. | style M12 |

### Consistency and structure

| ID | Finding | Raised by |
|---|---|---|
| **C21** | **Goals, CUJs and Non-Goals contradict the decisions.** Goal 2 and CUJ 2 still mention "due for refresh". Non-Goals mentions "labels… if chosen in open question 1". Goal 6, Q5 and §5 each list different protected routes. | structural M7, style M2/M5/M9 (Stage 5 Z5, Stage 6 F14/F25) |
| **C22** | **Numbers disagree.** Goal 5 says limits total "about 3 GB" vs 2.37 GB in the table; `slow-runner`'s 1 GB is "close to" a peak that can exceed it; sizes of 4.1 vs 4.38 GB and "11 GB" vs 12.6 GB; 820 vs 746 MB. | structural M9, style M3/M10/M11 (Stage 6 F18) |
| **C23** | **Goal 9 has no check, and Goal 4's "nightly disk report" is never defined.** | structural M8, style M8 |
| **C24** | **There are two "Open Questions" sections, every item in them is decided, and the text is stale** ("will be asked", "Q9 is open"). **Fix:** merge into one "Decisions" section. | structural M4, style nit (Stage 5 Z11) |
| **C25** | **Additional Resources and Future Improvements are H3s under the NFRs;** they should be H2s. | structural M5 |
| **C26** | **The Overview lists 5 pieces of work; the Technical Plan has 7 parts.** | structural M6 |

## Nits (grouped)

* **Ordering and grouping:**
  * Alternatives run C8–C11, then C7.
  * D6/D7 sit under "Hosting and data"; D8 is misgrouped.
  * Horizontal rules are used inconsistently.
  * Bullet styles are mixed.
  * The `slow-runner` box in the ASCII diagram is one column off.
* **Voice and wording:**
  * Second person ("you proposed it", "your SSH key").
  * Repeated "reconciling with the brief".
  * "recorded on purpose", "tiny", "which is acceptable", "does the job", "This is very critical", "keep happening".
* **Precision:**
  * "nightly disk report" and "the run's note" are undefined.
  * "explained in the rollout notes" has no named file.
  * The trigger for the 72 h → 24 h change names no adapters.
  * `JOBHUNT_SCRAPE_COUNTRIES, …` hides which variables exist.
  * The 200 ms scope differs between Goal 1, CUJ 1 and the NFR.
  * "costs a resume, not data".
  * The `sort_date` "takes no storage" claim ignores the index.
* **Technical:**
  * Caddy must strip `/api` (`handle_path`).
  * `ps` is missing from the slim image, and `_pid_alive` assumes a process is alive when `ps` fails. Add `procps`.
  * `files_dir` and `_touch_job_json` leftovers after Q7.
  * `settings.py:50` is missing from the "still reads config.yaml" list.
  * The open `/healthz` exposes disk use, runner status and the auth flag.
  * The NFR's "HTML/SVG/JS served as text/plain" no longer applies once only PDFs are kept.
* **Links:** the Verification Plan, `docs/*.md` and "fix 8a" are referenced but not linked.

---

## What needs your decision vs what can be fixed in the text

* **Decisions:**
  * B1: where listing-time fields are stored.
  * B2: whether `fast-runner` must refuse to launch a browser.
  * C2: a lease row, or accept the race.
  * C3: how authenticated downloads work.
  * C4: fail closed in production.
  * C5: whether Workday stays on.
  * C6: the cache cap before the skip rollout.
  * C7: window enforcement, and whether concurrency 2 has enough capacity.
  * C8: manual concurrency.
  * C13: a deny-list.
* **Text-only fixes**, which the resolver can propose directly: C11, C12, C16–C26 and all the nits.
