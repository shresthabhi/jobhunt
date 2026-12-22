# Workflow 3: four companies, four ways of scraping

This page follows four real companies through [workflow 1](1-adding-companies.md) (getting into
the queue) and [workflow 2](2-scheduled-scrape.md) (a scheduled scrape). They were chosen
because each one reaches its jobs differently and ends differently. The numbers are from the
database on 2026-12-21. Times in the database are UTC; the scheduling window is 09:00–18:00
New York time, which is 14:00–23:00 UTC in December.

| | Razorpay | Target | Cognizant | Tata 1mg |
|---|---|---|---|---|
| How its jobs are read | Greenhouse's public JSON API, one request | Workday's JSON API: list pages, then a detail request per job | A real browser reads its careers pages | Darwinbox API, refused by a bot wall |
| Adapter | `greenhouse` | `workday` | `generic_browser` | `darwinbox` |
| Got its adapter from | Discovery alone | Discovery alone | Discovery + a config file drafted by a tool, fixed by hand | A hand-written override |
| Lane | fast | slow (adapter) | slow (adapter) | fast |
| Last result | `OK`, 24 jobs | `OK`, 62 jobs, details partly skipped | `OK`, 1,014 jobs, 600 closed | `BLOCKED` every week, 0 jobs |

---

## View A: the same workflow, four outcomes (plain language)

```mermaid
flowchart TD
    subgraph R["Razorpay"]
        R1["CSV: Greenhouse,<br/>account 'razorpaysoftwareprivatelimited'"] --> R2["Discovery: link to the Greenhouse<br/>board found, account confirmed. OK"]
        R2 --> R3["Queue: fast lane, healthy,<br/>usually under a second"]
        R3 --> R4["Scrape: one request returns<br/>every job with its description"]
        R4 --> R5["24 jobs: 1 new, 1 reopened,<br/>1 edited, 2 closed"]
    end
    subgraph T["Target"]
        T1["CSV (regions file): Workday,<br/>careers URL only"] --> T2["Discovery: Workday host,<br/>tenant and site found. OK"]
        T2 --> T3["Queue: slow lane<br/>(Workday is always slow)"]
        T3 --> T4["Scrape: list pages filtered to India,<br/>details only for new + recent jobs;<br/>Workday host was cooling down after a 429"]
        T4 --> T5["62 jobs: 3 new, 1 reopened, 6 closed;<br/>those 4 saved without a description for now"]
    end
    subgraph C["Cognizant"]
        C1["CSV: Custom, careers URL"] --> C2["Discovery: job links on the page,<br/>no data feed. NEEDS_BROWSER"]
        C2 --> C3["Triage: a tool drafted a browser config;<br/>page-by-page reading added by hand"]
        C3 --> C4["Queue: slow lane<br/>(browser is always slow)"]
        C4 --> C5["Scrape: renders ~100 list pages,<br/>reads job details from the pages"]
        C5 --> C6["1,014 jobs: 27 new, 16 reopened,<br/>600 closed"]
    end
    subgraph M["Tata 1mg"]
        M1["CSV: no careers URL,<br/>platform 'Not found'"] --> M2["Discovery: homepage has<br/>no careers link. NO_CAREERS_PAGE"]
        M2 --> M3["Triage: you supplied the Darwinbox portal;<br/>override written with evidence"]
        M3 --> M4["Queue: fast lane"]
        M4 --> M5["Scrape: Cloudflare answers 403.<br/>Not bypassed. BLOCKED"]
        M5 --> M6["Retried once a week;<br/>jobs only via manual browser import"]
    end
```

---

## View B: which code each company goes through

All four start in the same place (`scheduler._tick` → `launcher.start` → `scrape.run_company`)
and part ways at `adapter_for`.

```mermaid
flowchart TD
    RC["scrape.py run_company()"] --> REF["adapters/runner.py company_ref()<br/>DB values + overrides.yaml"]
    REF --> AF["adapters/registry.py adapter_for()"]

    AF -->|"platform Greenhouse + token<br/>(from discovery)"| GH["adapters/greenhouse.py<br/>fetch_jobs(): GET boards-api.greenhouse.io/v1/boards/TOKEN/jobs?content=true"]
    AF -->|"platform Workday + host|tenant|site<br/>(from discovery)"| WD["adapters/workday.py<br/>fetch_jobs(): POST …/wday/cxs/target/targetcareers/jobs (20 per page, India facet),<br/>then GET detail per job unless known / older than 7 days / host cooling"]
    AF -->|"custom_configs/cognizant.yaml<br/>type: browser"| GB["adapters/generic_browser.py<br/>fetch_jobs(): Playwright renders list_url, follows paging,<br/>reads schema.org JobPosting from job pages"]
    AF -->|"overrides.yaml: platform Darwinbox,<br/>board_token 1mg.darwinbox.in"| DB["adapters/darwinbox.py<br/>fetch_jobs(): GET …/candidateapi/job/alljobs → 403<br/>raises AdapterError('blocked by Cloudflare')"]

    RC -.->|"Workday only: incremental hints<br/>known_ids, last_success_at"| WD
    GH & WD & GB --> POL["crawl/polite.py PoliteClient<br/>~1 req/s per domain; 3 s on Workday hosts"]
    DB --> POL
    WD -->|"429 earlier → host paused"| COOL["crawl/cooldowns.py<br/>data/scrape/host_cooldowns.json"]

    GH & WD & GB --> NORM["adapter.normalize() + base.finalize_job()"]
    NORM --> ST["storage.py persist_company()"]
    DB -->|"exception"| CLS["scrape._classify(): '403' / 'cloudflare' → BLOCKED"]
    ST --> CK["checkpoint.record_company()"]
    CLS --> CK

    MAN["You: make import COMPANY='Tata 1mg' FILES=~/Downloads/1mg.har"] --> MI["manual_import.py<br/>reads the HAR, no network"]
    MI --> DBN["DarwinboxAdapter.normalize()"] --> ST
```

---

## View C: what each company leaves behind

```mermaid
flowchart LR
    subgraph razor["Razorpay, run 770 (fast)"]
        RZ["24 jobs<br/>1 request, 0.4 s"]
    end
    subgraph tgt["Target, run 777 (slow)"]
        TG["62 jobs<br/>5 requests, 8 min"]
    end
    subgraph cog["Cognizant, run 771 (slow)"]
        CG["1,014 jobs<br/>132 requests, 6.7 min"]
    end
    subgraph one["Tata 1mg, run 762 (fast)"]
        OM["0 jobs<br/>1 request, 7 s"]
    end

    RZ -->|"description.txt/.html, job.json,<br/>raw_response.json"| F1[/"data/jobs/razorpay/4715389005/ …"/]
    TG -->|"same files; listing-only jobs keep<br/>their stored description"| F2[/"data/jobs/target/…"/]
    CG -->|"same files + page.html<br/>(the rendered job page)"| F3[/"data/jobs/cognizant/…"/]

    RZ & TG & CG -->|"upsert, new / closed / reopened"| JOBS[("jobs")]
    RZ & TG & CG -->|"first sightings"| NJE[("new_job_events")]
    RZ & TG & CG & OM -->|"one checkpoint row each"| CR[("company_runs")]
    OM -->|"BLOCKED: … HTTP 403 …"| RE[("run_errors")]
    RZ & TG & CG & OM -->|"status, error, last_note"| CO[("companies")]
    TG -.->|"earlier 429"| HC[/"host_cooldowns.json:<br/>myworkdayjobs.com"/]
    RZ & TG & CG & OM -->|"live entry"| LV[/"data/scrape/live/run_id.json"/]
    NJE --> NEWCSV[/"data/scrape/new_jobs/run_id.csv"/]
```

---

## Example 1: Razorpay (Greenhouse API, the easy case)

**Getting in (workflow 1).**

| Step | What happened |
|---|---|
| CSV (`companies.csv`) | `ats_platform = Greenhouse`, `ats_board_token = razorpaysoftwareprivatelimited`, `api_endpoint` set, verified with 31 jobs |
| Seed | `companies` row, slug `razorpay`, `csv_platform = Greenhouse` |
| Discovery (2026-11-27) | Evidence: `link: https://job-boards.greenhouse.io/razorpaysoftwareprivatelimited`. Probe confirmed the token (23 jobs reported). `status = OK`, `adapter_tag = greenhouse`, no correction (the CSV was right) |
| Triage | None needed |
| Adapter | `greenhouse.can_handle`: platform is Greenhouse and a token is set → yes |

**A scheduled scrape (workflow 2), run 770 on 2026-12-21.**

1. 14:14 UTC tick: the fast lane was idle. The planner had Razorpay in group 0 ("fast", a few
   seconds usually). It went into chunk `auto fast: 25 companies, ~5 min`.
2. `greenhouse.fetch_jobs` made **one** request: the board API with `content=true` returns every
   job *with* its description, so there are no detail requests at all.
3. 24 jobs came back. Storage compared them with Razorpay's stored rows (60 over time, open and
   closed): 22 continuing, **1 new** (a `new_job_events` row), **1 reopened** (a closed job back on the
   board), 1 of the seen-again jobs edited (`content_hash` changed), **2 closed**. Closing was
   allowed: the fetch was complete and 24 is far above half of the previous active count.
4. Checkpoint: `company_runs` row (OK, 24 jobs, 0.4 s, 1 request, complete).
5. The planner will skip it for the rest of the day ("done today").

**Why it is easy:** one public endpoint, full data, no paging, no detail requests. Most
Greenhouse, Lever, Ashby and SmartRecruiters companies look like this.

---

## Example 2: Target (Workday, the slow and rate-limited case)

**Getting in.**

| Step | What happened |
|---|---|
| CSV (`companies_regions_2026-11-30.csv`) | `ats_platform = Workday`, careers URL `https://target.wd5.myworkdayjobs.com/targetcareers`, no token. `regions = Bengaluru` (not read by code) |
| Seed | Run with that file as the argument. Slug `target` |
| Discovery (2026-12-01) | Navigated to the Workday board; the token for Workday is `host|tenant|site` = `target.wd5.myworkdayjobs.com|target|targetcareers`. Probe OK, **2,000 jobs reported** (the whole global board) |
| Adapter | `workday` (platform Workday + token) |

**A scheduled scrape, run 777 on 2026-12-21.**

1. 14:41 UTC: chunk `auto slow: 14 companies, ~39 min` in the slow lane (Workday is always slow).
   The day before (run 756) Target had failed with `HTTP 429` on the list request, so it was in
   group 2 ("failed last time") and ran late in the chunk, at 14:59.
2. Before calling the adapter, `scrape.run_company` gave it **incremental hints**: the job ids
   already stored with a description, and the last successful run time.
3. `workday.fetch_jobs`:
   - asked for India only, using the board's `Location_Country` facet (`config.yaml`
     `scrape.countries: ["India"]`), so 62 jobs instead of 2,000;
   - read the list in pages of up to 20 jobs (5 requests in all, 3 s apart on Workday hosts);
   - decided which jobs need a detail request (`scrape.workday_detail_days: 7`): 20 already
     stored → skipped, 38 posted more than 7 days ago → skipped, and the remaining **4 (the 3 new jobs and the
     reopened one) got no detail request because the `myworkdayjobs.com` host was cooling
     down** after a 429.
   - Its note on the company says exactly that: *"details skipped: 20 already stored, 38 older
     than 7 days; 4 without details (host cooldown)"*.
4. Storage: 58 continuing, 3 new, 1 reopened, 6 closed. All 62 were saved "listing only", so
   for the known jobs the stored description, posted date and closing date were **kept**
   (`KEEP_IF_MISSING`), not blanked. Those 4 have no description yet; because they are not in
   `known_ids` (which needs a stored description), the next run that is not cooling down
   fetches their details.
5. Checkpoint: OK, 62 jobs, 8 minutes, 5 requests, complete.

**What to remember:** Workday is where rate limits, partial runs and "details skipped" happen.
The data is still correct (nothing is guessed or blanked), but descriptions can lag a day.

---

## Example 3: Cognizant (browser-rendered careers site)

**Getting in.**

| Step | What happened |
|---|---|
| CSV (`companies.csv`) | `ats_platform = Custom`, careers URL `https://careers.cognizant.com/india-en/jobs/`, "Not verified" |
| Discovery (2026-11-27) | No known ATS and no JSON feed, but 11 job-looking links on the rendered page → `Custom (HTML)`, **`NEEDS_BROWSER`** |
| Triage, part 1 | `gen_browser_configs` read the cached page HTML and drafted `custom_configs/cognizant.yaml`: `type: browser`, `list_url`, and `job_link_regex: ^https://careers\.cognizant\.com/india\-en/jobs/[^?#]+` (`auto_generated: true`) |
| Triage, part 2 (2026-12-10, by hand) | The first runs read only page 1 and **wrongly closed** jobs that had moved to page 2. A `paging` block was added (`?page={page}`, and `next_selector` so a page that renders empty does not end paging silently), plus `minimum_timeout_seconds: 7200` because a first full run reads ~186 list pages and ~1,800 job pages |
| Adapter | `generic_browser` (`can_handle`: the config file exists with `type: browser`) |

**A scheduled scrape, run 771 on 2026-12-21.**

1. 14:14 UTC: chunk `auto slow: 16 companies, ~19 min` (the browser adapter is always slow).
2. `generic_browser.fetch_jobs` started headless Chromium, rendered the list page and followed
   101 more list pages: 1,015 job links. 27 job pages were opened for their schema.org
   `JobPosting` data; the other **987 jobs were saved from the listing** (already known).
3. Storage: 971 continuing, 27 new, 16 reopened, **600 closed**. The day before it had 1,571 jobs.
   The collapse guard only stops closing when a fetch finds under **half** of the active jobs;
   1,014 is more than half, so 600 jobs were closed.
4. Checkpoint: OK, 1,014 jobs, 6.7 minutes, 132 requests, complete.

**What to remember:** browser sites depend on a config a person maintains. A board that really
shrank and a paging problem look the same to the code until the drop passes 50 %. A large
`jobs_closed` on a browser or custom company is worth a look on the run's page before trusting it.

---

## Example 4: Tata 1mg (blocked Darwinbox)

**Getting in.**

| Step | What happened |
|---|---|
| CSV (`companies.csv`) | No careers URL, `ats_platform = Not found` ("search budget exhausted") |
| Discovery (2026-11-27) | Started from the website; the homepage had no careers link → **`NO_CAREERS_PAGE`** |
| Triage (2026-11-29) | You supplied the careers portal, which opens in a normal browser. An entry in `overrides.yaml`: `platform: Darwinbox`, `board_token: 1mg.darwinbox.in`, `careers_url: https://1mg.darwinbox.in/ms/candidatev2/main/careers/allJobs`, with evidence that Darwinbox sits behind Cloudflare for crawlers |
| Adapter | `darwinbox` (platform Darwinbox + token, both from the override). From now on it is scheduled, even though discovery never found it |

**A scheduled scrape, run 762 on 2026-12-21.**

1. 14:03 UTC, right after the window opened: chunk `auto fast: 25 companies, ~2 min`.
2. `darwinbox.fetch_jobs` called the job list API once and got **HTTP 403 from Cloudflare**. The
   adapter raises an error; nothing is bypassed.
3. `scrape._classify` sees "Cloudflare" / "403" → **`BLOCKED`**. No jobs are saved.
4. Checkpoint: a `company_runs` row (BLOCKED, 7 s, 1 request), a `run_errors` row, and
   `companies.status = BLOCKED` with the error text.
5. The planner now skips it for 7 days ("BLOCKED; retried weekly"). Its attempts:
   2026-11-29, 11-30, **12-07, 12-14, 12-21**: every Monday at the window opening, because by
   then it is overdue (no success ever) and its 7-day block has just expired.

**The way to get its jobs anyway:** open the portal in your own browser, save the Network tab as
a HAR file, then `make import COMPANY="Tata 1mg" FILES=~/Downloads/1mg.har`
([manual_import.md](../code/backend/jobhunt/manual_import.md)). That reads only the saved file,
saves the jobs through the same storage code under a `scrape_runs` row with `kind = 'import'`,
and closes missing jobs only when the capture provably holds the full list. The company stays
`BLOCKED`: the import adds jobs, it does not make the site scrapable. It has not been done for
Tata 1mg yet, so it has 0 jobs.

---

## Side by side: what each run did to the database

| | Razorpay | Target | Cognizant | Tata 1mg |
|---|---|---|---|---|
| Run, lane | 770, fast | 777, slow | 771, slow | 762, fast |
| Requests / time | 1 / 0.4 s | 5 / 8 min | 132 / 6.7 min | 1 / 7 s |
| Jobs returned | 24 | 62 | 1,014 | — |
| New / reopened / closed | 1 / 1 / 2 | 3 / 1 / 6 | 27 / 16 / 600 | — |
| Saved from listing only | 0 | 62 | 987 | — |
| Complete fetch | yes | yes | yes | — |
| `company_runs.status` | OK | OK | OK | BLOCKED |
| Next attempt | tomorrow (done today) | tomorrow | tomorrow | in 7 days |
