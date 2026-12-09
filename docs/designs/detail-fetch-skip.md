# Detail-Fetch Skip: Don't Re-download Job Pages We Already Have

*   **Author:** abhinav_github
*   **Status:** Proposed
*   **Date:** 2026-12-09
*   **Split from:** [scraper-hetzner-readiness.md](scraper-hetzner-readiness.md) on 2026-12-09 (author decision D1 B). Background: [concepts_brief.md](../brainstorms/2026-12-07-hosting-and-matching/concepts_brief.md) fix 8a, the job-ID audit (`backend/jobhunt/tools/audit_job_ids.py`), and the review reports in the project root.

--------------------------------------------------------------------------------

## Overview

When jobhunt scrapes a company, it reads the job **list page** and then downloads each job's **detail page** for the full description. Only the Workday adapter skips detail pages for jobs it already has. The other 14 adapters download every job's page again once its 72-hour cache entry expires.

This design makes skipping available to every adapter, **safely**: a job is skipped only when tonight's list entry matches the list entry saved last time, and an adapter is switched on only after it passes a set of job-ID tests. It was split out of the hosting design because hosting doesn't depend on it, and it holds the riskiest correctness questions.

**Until this design ships:** Workday keeps its current ID-only skip unchanged, every other adapter keeps re-downloading as today, and the HTTP cache keeps its 72-hour detail lifetime.

## The Problem

**1. Detail pages are downloaded again and again.**
* Only the Workday adapter skips jobs whose description is already stored (`known_ids`, `adapters/workday.py:352`).
* The other 14 adapters that fetch detail pages request every job's page again once its 72-hour cache entry expires.
* The cost: wasted requests, more 429 "too many requests" responses, slower runs, and cache growth.

**2. Extending the skip to other adapters isn't safe yet.**
* The skip trusts the job ID. If two different jobs share an ID, the second never gets its own description and shows the first one's text. Nothing reports an error.
* The 2026-12-08 audit (`backend/jobhunt/tools/audit_job_ids.py`) found:
  * 110 `html_cards` jobs whose IDs are hashes of title + location, so two openings with the same title and city collide.
  * 130 jobs whose IDs are title slugs, labels or card positions. Nitor Infotech's `1-section`, `2-section` shift whenever a job is removed.
  * 4,566 `generic_browser` jobs whose ID exists only on the detail page, so it can't be checked before the fetch.
* The Ameriprise investigation showed that changing an adapter's ID rule gives every job at that company a new ID. The old rows are cleaned up only on the next successful run, which took 7 days there.


## Goals

1. **Fewer detail requests.** On adapters with the skip turned on, detail requests per run fall to roughly the number of new jobs plus jobs whose list entry changed (`id_mismatch`). *Check:* `company_runs.requests` per company, compared over a week before and a week after.
2. **No silent wrong descriptions.**
   * The skip is turned on only for adapters, or single companies, that pass the ID tests.
   * Every skipped job whose listing title, location or URL differs from the stored row is fetched again and logged as an `id_mismatch`.
   * *Check:* the tests in `backend/tests/`, the audit script reports no unexplained hits, and `id_mismatch` counts appear on the scrape health page.

## Non-Goals

*   **Fixing every unsafe ID rule.** This design makes the skip safe by keeping it off where IDs are unsafe. Fixing those companies' ID rules, for example Nitor's card positions, is follow-up work per company.
*   **Hosting, memory, disk, auth.** Covered by [scraper-hetzner-readiness.md](scraper-hetzner-readiness.md).
*   **Refreshing descriptions by age.** Decided below (Q2).

## Decisions

*   ~~**Q2: Refresh rule for skipped jobs.**~~ **Decided 2026-12-08 (author): refresh only when the listing changes.**
    * A stored description is fetched again only when the listing's title, location or URL differs from the stored row (`id_mismatch`). There's no refresh by age.
    * Accepted risk: an edit to the description alone is never picked up while the job stays listed.
    * Rejected: refreshing after 14 or 30 days.
*   **Compare list entry with list entry, using three raw list values** (author, 2026-12-09, fixing review blocker B1/R1). See the Technical Plan.

### Review findings this design must still resolve

From [resolution-report.md](reviews/scraper-hetzner-readiness/resolution-report.md) and [stage9-implementation-readiness-round1.md](reviews/scraper-hetzner-readiness/stage9-implementation-readiness-round1.md):

* **R7:** `record_fixture` can't save a recording today (it fails on a frozenset field), always overwrites, and records without the real settings. Fix it first, with an `--out` folder for second-day recordings.
* **P3-a:** `known` is only loaded for `INCREMENTAL_ADAPTERS = {"workday"}`; load it for every adapter with the skip on.
* **P3-c:** define `SkipStats` (where it lives, its fields) and add `checkpoint.py` / `run_history.py`, which write `company_runs`.
* **P3-d:** for each adapter, describe what `normalize()` produces from a list entry alone, and test that the job is kept.
* **P3-e:** darwinbox has no fixture (keep it off); name the `custom_json` fixture folders used.
* **P3-f:** the scrape-health models live in `scrape_health.py`, not `schemas.py`; add `frontend/src/lib/api.ts`.
* Stage 6 F13 / gate test 2 must be listed in the test file.
* The tests depend on the real `config.yaml` (`countries: India`), since passing settings to adapters is postponed.

## Critical User Journeys (CUJs)

### CUJ 1: A scheduled scrape skips known jobs

*   **Given**: an adapter with `skip_known_details` on, and a company with 300 listed jobs, of which 290 are already stored with descriptions.
*   **When**: the scheduler scrapes that company.
*   **Then**:
    * About 10 detail pages are requested: the new jobs, plus any whose list entry changed (`id_mismatch`).
    * The 290 known jobs are recorded from their listing entries, stay active, and keep their stored descriptions.
    * The run's note shows how many jobs were skipped.

### CUJ 2: An ID collision is caught instead of hidden

*   **Given**: the skip is on for a company, and a new job arrives with an ID that already belongs to a stored job with a different title.
*   **When**: the scrape compares the listing with the stored row before skipping.
*   **Then**: the detail page is fetched anyway, the row gets the new description, and an `id_mismatch` is logged and shown on the scrape health page.


## Technical Plan

### Detail-fetch skip with the ID gate

**Compare list entry with list entry (revised 2026-12-09 after Stage 7 B1 / Stage 9 R1).**
* **Why the first version broke.** It compared tonight's list entry with the stored `role_title`, `location_raw` and `source_url`. Those columns are written from the **detail page**: Workday stores `location` + `additionalLocations` from the detail page and an absolute URL, while its listing shows "2 Locations" and a relative `externalPath`. They never match, so every known job would be re-downloaded and logged as a mismatch.
* **The rule now.** Both sides of the comparison come from the **list page**, read by the same adapter code. The detail page is never part of the "has this changed?" test.
* **Three new nullable columns on `jobs`:**

  | Column | Holds |
  |---|---|
  | `listing_title` | The job title exactly as the list entry showed it |
  | `listing_location` | The location text exactly as the list entry showed it (e.g. "2 Locations") |
  | `listing_url` | The job link exactly as the list entry gave it, query string included |

  About 200 bytes per job: roughly 12 MB for today's 62k jobs.
* **Written on every save.** Each adapter puts these three values on the `RawJob` it returns (new fields `listing_title`, `listing_location`, `listing_url`). `storage.py` writes them on every save, including listing-only saves of skipped jobs, so they always reflect the latest list entry.
* **Only stable fields.** Values that change by themselves every day ("Posted 3 days ago", result counts, sort position, session tokens) are never put in these fields. If they were, nothing would ever be skipped.
* **Why raw values, not a hash.** A hash of the same three values would make the same skip decision. Raw values cost a few megabytes more, but they show *which* field changed and *from what to what*, which matters for debugging a one-person system.
* `scrape.py` builds `known`: a map from `job_id` to the stored `(listing_title, listing_location, listing_url)` for jobs whose description is stored. `CompanyRef.known_ids` is replaced by `CompanyRef.known`.

**A shared decision helper in `adapters/base.py`.**
* An adapter calls it for each listing entry before requesting the detail page, passing the listing's job ID and its title, location and URL as the list shows them:

  ```text
  detail_decision(company, job_id, title, location, url) -> FETCH | SKIP, reason
    FETCH "new"             job_id not in company.known
    FETCH "listing_dup"     job_id appears twice in this listing
    FETCH "no_listing_record" job is known, but its listing_* columns are all NULL (saved
                            before this change): fetch once, and the save fills them in
    FETCH "unverifiable"    the list entry gives none of title, location or URL
    FETCH "id_mismatch"     a stored listing_* value differs from tonight's list entry
                            (compared after trimming leading/trailing whitespace only)
    SKIP  "known"           otherwise
  ```

* **Comparison rule:**
  * Values are compared after trimming surrounding whitespace only. No case-folding, no URL rewriting: both sides came through the same code, so any other difference is a real change.
  * A field the list entry doesn't provide (None) isn't compared.
  * A one-character change in the list entry (a comma in the title, say) causes one extra download. That is the safe direction to be wrong in: the worst case is a wasted request, never a wrong description.
* **Refresh (Q2):** there's no refresh by age. A stored description is fetched again only when the list entry changes (`id_mismatch`).

**First run after rollout: filling in the list values.**
* Every job saved before this change has empty `listing_*` columns, so the first run for an adapter with the skip on re-downloads each of its known jobs once (`no_listing_record`), and the save records the list values. From the second run on, the skip works.
* Scale, measured 2026-12-09 (active jobs that already have a description, so would be re-downloaded once):

  | Adapter group | Companies | Jobs to re-download once | Longest single company |
  |---|---|---|---|
  | First rollout: `successfactors`, `oracle_hcm`, `phenom`, `smartrecruiters`, `eightfold` | 63 | 18,209 | 5,181 (one SuccessFactors tenant) |
  | Next: `ripplehire`, `workable`, `zoho_recruit`, `pyjamahr`, `peoplestrong` | 38 | 3,636 | 1,435 |
  | `custom_json` (per company, if enabled) | 61 | up to 5,723 | 2,031 |
  | `workday` (if it moves to this rule) | 51 | 1,634 | — |
  | **All of the above** | | **≈ 29,200** | |

* **Why this is not extra load compared with today.** These adapters (all except Workday) already re-download every detail page each time its 72-hour cache entry expires. A refill of ~21,800 pages for the first two groups is about the same as one normal 3-day cache cycle. Pages still in the 72-hour cache are served from disk, so part of the refill costs no network request at all.
* **How long it takes.** Requests to one site are spaced 1 s apart (Workday hosts: 3 s, shared across all Workday tenants), and different companies run side by side. The slowest piece is the largest single company: 5,181 pages ≈ 1.5 hours. Workday's 1,634 pages at 3 s ≈ 1.4 hours. Everything fits inside one 00:00–09:00 window; if a company doesn't finish, its remaining jobs carry over to the next night.
* **Rollout order keeps the spike small.** Adapters are switched on one at a time (see "Turning it on"), so each refill is a single adapter's jobs, not all 29,200 at once.
* **Workday is not regressed.** Workday already skips known jobs today, by ID alone. Until Workday itself passes the gate, it keeps today's ID-only skip and simply records its list values on every save; it moves to the full rule only after its gate passes. Its refill (1,634 pages) happens then, once.

**Turning it on.**
* `skip_known_details` is resolved in this order:
  1. The per-company setting in `adapters/custom_configs/<slug>.yaml`, if present.
  2. Otherwise, the list in `config.yaml` → `scrape.skip_known_details: [workday, greenhouse, ...]`.
  3. Otherwise off.
* `html_cards` and `generic_browser` may only be turned on per company.
* `generic_browser` **can't** be turned on until its ID rule changes, because its ID comes from the detail page (4,566 jobs). The design keeps it off. See Future Improvements.

**What a skipped job looks like in storage.**
* The adapter returns the listing entry with `listing_only=True`. `storage.py` already keeps the stored detail fields in that case (`storage.py:179`), marks the job seen and keeps it active.

**Visibility.**
* `company_runs` gains `skipped_known` and `id_mismatches` (integers).
* The scrape health page shows both per company and per run.
* Every `id_mismatch` is also written to `run_errors`, with the job ID and the field that differed, so a collision can be traced.

**The gate before any adapter is turned on.** All five must pass:

| Test | Where | Pass condition |
|---|---|---|
| 1. Listing ID = stored ID | `backend/tests/test_known_detail_skip.py`, one case per adapter, using recorded fixtures | For every fixture job, the ID passed to `detail_decision` equals the `job_id` that normalisation saves |
| 2. No duplicates within one run | Same file, plus the helper's runtime check | Fixture listings have unique IDs. At runtime, duplicates are always fetched (`listing_dup`) |
| 3. Stable across runs | Same file, two fixture recordings of the same board taken on different days | No job with an unchanged title, location and URL gets a different ID |
| 4. Database audit | `uv run python -m jobhunt.tools.audit_job_ids --adapter <tag>` | Exit code 0, or every hit explained in the rollout notes |
| 5. Second pass skips | `backend/tests/test_known_detail_skip.py`: run the adapter twice over the same fixture, saving between runs | Every job returns SKIP "known" on the second pass. Any `id_mismatch` here means the adapter's `listing_*` values are not stable (added 2026-12-09, Stage 7 B1) |

**Before/after measurement (goal 2).** Record a week of `company_runs.requests` per company before turning the flag on for an adapter.


## Alternatives Considered


#### B1: Extend Workday's `known_ids` skip as it is: ID only, no listing check
*   **Pros**: the smallest change. The skip already works this way for Workday.
*   **Cons**: a reused or colliding ID silently keeps the wrong description. The 2026-12-08 audit found 240 jobs with ID shapes at risk.
*   **Reason for Rejection**: Rejected by author ("This is very critical"). Every skip must check the stored title, location and URL, and the gate must pass first.

#### B2: Refresh skipped descriptions after 14 or 30 days (Q2)
*   **Pros**: picks up edits that don't change the listing.
*   **Cons**: about 7% (14 days) or 3–4% (30 days) of known jobs fetched again every day. It also needs a new `detail_fetched_at` column.
*   **Reason for Rejection**: Rejected by author. Fetch again only when the listing's title, location or URL changes.

#### B3: Turn the skip on for `generic_browser` by matching URLs
*   **Pros**: covers the 4,566 jobs whose ID only exists on the detail page.
*   **Cons**: needs a second lookup (`known_urls`), and its own stability test, since job URLs can carry session parameters.
*   **Reason for Rejection**: deferred to Future Improvements. The adapter stays off.


## Future Improvements

*   **URL-based skip for `generic_browser`.** Look jobs up by `source_url` (`known_urls`), so the 4,566 jobs whose ID only exists on the detail page can skip safely. This needs its own stability test for URLs.
*   **Fix unsafe ID rules per company.** For example, Nitor Infotech's card-position IDs, and `html_cards` boards that hash title + location. Each fix needs the audit run before and after, and turns the skip on for that company.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### Implementation items (numbered as in the hosting design, so review reports still match)

#### 14. `backend/alembic/versions/<new>_company_runs_skip_counters.py` (Create)
*   **Type / Scope**: migration.
*   **Proposed Changes**:
    * Add `company_runs.skipped_known INTEGER NULL` and `company_runs.id_mismatches INTEGER NULL`.
    * Add `jobs.listing_title TEXT NULL`, `jobs.listing_location TEXT NULL` and `jobs.listing_url TEXT NULL`. No backfill: existing rows stay NULL and are filled by the next save (see "First run after rollout" in the Technical Plan).
    * `down_revision` = the latest migration at the time (today `e3a9c4b7d2f1`; the hosting design's `scrape_requests` migration if that lands first). `downgrade()` drops all five columns.

#### 15. `backend/jobhunt/models.py` (Modify)
*   **Type / Scope**: ORM.
*   **Proposed Changes**: add the two `CompanyRun` columns and the three `Job.listing_*` columns. `listing_*` are not part of `content_hash`, so a changed list entry alone doesn't put the job on the change feed.

#### 15a. `backend/jobhunt/adapters/base.py` `RawJob` and `backend/jobhunt/storage.py` (Modify)
*   **Type / Scope**: adapter data model and storage.
*   **Proposed Changes**:
    * `RawJob` gains `listing_title`, `listing_location`, `listing_url: str | None = None`. Each adapter fills them from the list entry exactly as received, with only stable fields (never relative dates, counts or session tokens).
    * `storage.persist_company` copies them onto the row on every save, including the `listing_only` path (`storage.py:179`), so skipped jobs keep their list values current.

#### 16. `backend/jobhunt/adapters/base.py` (Modify)
*   **Type / Scope**: adapter base.
*   **Proposed Changes**:
    * Replace `CompanyRef.known_ids: frozenset[str]` with `known: Mapping[str, KnownJob]`, where `KnownJob` is a frozen dataclass of the stored `listing_title, listing_location, listing_url`, all nullable.
    * Add `skip_enabled: bool` on `CompanyRef`, resolved by the runner.
    * Add `detail_decision(company, job_id, title, location, url, seen: set[str]) -> tuple[bool, str]`, where `title`, `location` and `url` are tonight's list-entry values. It returns `(should_fetch, reason)`:
      * reasons: `"new"`, `"listing_dup"`, `"no_listing_record"`, `"unverifiable"`, `"id_mismatch:<field>"` (the first field that differs) or `"known"`.
      * It compares after `strip()` only: no case-folding and no URL rewriting.
      * A list value of None isn't compared. If all three stored values are None, it returns `"no_listing_record"`.
      * When `skip_enabled` is false, it always returns `(True, "disabled")`.
    * Add a `SkipStats` counter that adapters fill and the runner reads.

#### 17. `backend/jobhunt/scrape.py` (Modify)
*   **Type / Scope**: scrape runner.
*   **Proposed Changes**:
    * `_incremental_hints` selects `job_id, listing_title, listing_location, listing_url` for rows with a description and builds `known`. It runs for every adapter whose `skip_enabled` is true, not only the `INCREMENTAL_ADAPTERS` set (today `{"workday"}`).
    * Workday keeps today's ID-only skip until it is added to `skip_known_details`; until then its `known` check stays `job_id in known` while its list values are recorded on every save.
    * `skip_enabled` is resolved in this order:
      1. per-company `skip_known_details` in the custom config, if set
      2. adapter tag in `ScrapeSettings.skip_known_details`
      3. otherwise false
    * `html_cards` and `generic_browser` are only turned on by the per-company setting. `generic_browser` is forced off.
    * After each company, `SkipStats` is written to `company_runs.skipped_known` / `id_mismatches`. Each mismatch becomes a `RunError` row with kind `id_mismatch` and the job ID and field in its message.

#### 18. `backend/jobhunt/adapters/workday.py` (Modify)
*   **Type / Scope**: adapter.
*   **Proposed Changes**:
    * Fill `RawJob.listing_title` / `listing_location` / `listing_url` from the list entry's `title`, `locationsText` and `externalPath`, exactly as received.
    * The `if jid in company.known_ids` check becomes a `detail_decision(...)` call with those same three values, once Workday is in `skip_known_details`. Until then the ID-only check stays.
    * The existing age window (`skipped_old`) runs after it, unchanged.

#### 19. `backend/jobhunt/adapters/{phenom,smartrecruiters,eightfold,oracle_hcm,successfactors,darwinbox,workable,zoho_recruit,peoplestrong,ripplehire,pyjamahr,custom_json,html_cards}.py` (Modify)
*   **Type / Scope**: adapters, 13 files.
*   **Proposed Changes**:
    * Fill `RawJob.listing_title` / `listing_location` / `listing_url` from the list entry, using only fields that don't change by themselves (no "N days ago", counts or session tokens).
    * Before each detail request, call `detail_decision` with that board's listing ID and the same three values.
    * On skip, return the `RawJob` with `listing_only=True` and no detail.
    * Each adapter's listing field names are taken from its existing fixture under `backend/tests/fixtures/<adapter>/`.
    * A listing that gives none of title, location or URL returns `"unverifiable"` and always fetches.
    * `generic_browser.py` doesn't call it; it stays off.

#### 20. `backend/jobhunt/adapters/custom_configs/README_configs.md` (Modify)
*   **Type / Scope**: docs.
*   **Proposed Changes**: document the per-company `skip_known_details: true|false` key, and the rule that it's allowed only after `audit_job_ids --adapter` and the fixture tests pass.

#### 21. `config.yaml` (Modify)
*   **Type / Scope**: config.
*   **Proposed Changes**: add `scrape.skip_known_details: []`, empty at first. Adapters are added one at a time after their gate passes.

#### 22. `backend/jobhunt/api/scrape_health.py`, `backend/jobhunt/schemas.py`, `frontend/src/pages/ScrapeHealth.tsx` (Modify)
*   **Type / Scope**: API and UI.
*   **Proposed Changes**: expose `skipped_known` and `id_mismatches` per company and per run, and show them as two columns in the scrape health tables. Any company with `id_mismatches > 0` in its last run gets a red marker.

#### 23. `backend/tests/test_known_detail_skip.py` (Create)
*   **Type / Scope**: tests (the gate).
*   **Proposed Changes**:
    * Unit tests for `detail_decision`: new, known, listing_dup, a mismatch on each field, unverifiable, disabled, and URL query-string normalisation.
    * For each of the 14 adapters that call it:
      * **Gate test 1.** Run the adapter on its recorded fixture, and check that the ID passed to `detail_decision` equals the `job_id` from `normalize()` for every job.
      * **Gate test 3.** Where two recordings exist, check that no job keeps its title, location and URL but changes its ID.
    * Plus an end-to-end case: a known job whose listing title changed is fetched, stored with the new description, and counted in `id_mismatches`.

#### 24. `backend/tests/fixtures/<adapter>/` (Create recordings as needed)
*   **Type / Scope**: test fixtures.
*   **Proposed Changes**: a second recording, on a different day, for each adapter going into the first rollout. It's captured with `jobhunt.adapters.record_fixture` and used by gate test 3.

#### 25. `backend/tests/test_workday_fallbacks.py`, `test_storage.py` (Modify)
*   **Type / Scope**: tests.
*   **Proposed Changes**: replace `known_ids=` with `known={...}` and `skip_enabled=True`. Assert that a skipped job keeps its stored description (the `listing_only` path in `storage.py:179`).


--------------------------------------------------------------------------------

*Drafted with EGM*
