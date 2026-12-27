# Workflow 6: three ways to scrape, three companies each

[Page 3](3-worked-examples.md) follows four companies from the CSV to the console. This page
looks only at the scrape itself: three methods, three companies per method, and for each one
the database rows and files it changed.

| | Easy: one API call | Complicated: list, then details | Different: read web pages |
|---|---|---|---|
| Adapter | [`greenhouse`](../code/backend/jobhunt/adapters/greenhouse.md) | [`workday`](../code/backend/jobhunt/adapters/workday.md) | [`generic_browser`](../code/backend/jobhunt/adapters/generic_browser.md) |
| Source gives | JSON with every job and its full text | JSON list, 20 jobs per page, no text. One more request per job for the text | HTML pages made for people |
| Needs per company | An account name (`stripe`) | `host\|tenant\|site` | A config file: where the list is, which links are jobs, how to turn the page |
| Usual trouble | Almost none | Rate limits and bot checks on a host that hundreds of employers share | The site changes and the config no longer fits |
| Lane | fast | slow | slow |
| **Examples** | [Zenoti](#zenoti-a-normal-day), [Stripe](#stripe-a-big-board-with-edits), [Commvault India](#commvault-india-a-first-scrape) | [Wells Fargo](#wells-fargo-a-normal-day), [Genpact](#genpact-a-big-backlog), [GE HealthCare](#ge-healthcare-stopped-half-way) | [SAP](#sap-no-browser-needed), [ServiceNow](#servicenow-the-site-changed-its-ids), [Jio Platforms](#jio-platforms-never-sees-the-whole-list) |

All numbers are from the runs of 2026-12-24 in `data/jobhunt.db`. Database times are UTC; file
times and `scrape.log` are New York time (5 hours earlier).

---

## What all three methods share

Only the middle box differs. Everything before and after it is the same code for every company.

```mermaid
flowchart LR
    A["scrape.py<br/>run_company()"] --> B["adapters/runner.py + registry.py<br/>which adapter?"]
    B --> H["scrape.py _incremental_hints()<br/>which jobs already have text?"]
    H --> M{{"<b>adapter.fetch_jobs()</b><br/>the method: easy, complicated or different"}}
    M <--> P["crawl/polite.py<br/>delay, cache, back-off"]
    M --> N["adapter.normalize()<br/>+ base.finalize_job()"]
    N --> S["storage.py persist_company()"]
    S --> C["checkpoint.py record_company()"]
```

The adapter hands storage two things: a list of jobs, and whether the list is **complete**.
Each job is either **full** (this run read its text) or **listing only** (seen in the list, text not
requested). Those two facts decide what is written:

| What the run saw | `jobs` row | `job_events` | Files in `data/jobs/{company}/{job}/` |
|---|---|---|---|
| A new job | Inserted | `opened` (plus a `new_job_events` row) | All files written. A listing-only new job gets no `description.*` |
| A known job, full | Fields and `last_seen_at` updated | `edited` if the employer changed something | All files rewritten, even if nothing changed |
| A known job, listing only | `last_seen_at` updated; a missing posting date may be filled in | None | Only `job.json` |
| A closed job, back again | `is_active = 1` | `reopened` | As for a known job |
| An open job missing from a **complete** list | `is_active = 0` | `closed` | Only `job.json` (`closed_detected_at` added) |
| An open job missing from a **partial** list | **Nothing** | None | None |

Every company also gets one `company_runs` row, an update to its `companies` row, a line in
`data/scrape/scrape.log`, and an entry in `data/scrape/live/run_{id}.json`. At the end of the
run its new jobs go into `data/scrape/new_jobs/run_{id}.csv`, and
`data/discovery/adapter_coverage.csv` is rewritten. The company sections below list only what is
specific to each company.

---

## Method 1, easy: one API call (Greenhouse)

**In plain words:** ask Greenhouse for the company's board. One answer holds every job with its
full description. Nothing to page through, nothing to skip.

```mermaid
sequenceDiagram
    participant S as scrape.py
    participant G as greenhouse.py
    participant P as polite.py
    participant W as boards-api.greenhouse.io
    participant D as storage.py
    S->>G: fetch_jobs(token = "zenoti")
    G->>P: GET /v1/boards/zenoti/jobs?content=true
    P->>W: one request
    W-->>P: all jobs, with descriptions
    P->>P: save the answer in data/cache/http/
    P-->>G: JSON
    G-->>S: 56 full jobs, complete
    S->>D: persist_company()
    D->>D: 8 inserted, 48 updated, 1 closed (one transaction)
```

| | Zenoti | Stripe | Commvault India |
|---|---|---|---|
| Run | 860 | 853 | 887 |
| Requests / time | 1 / 0.4 s | 1 / 1.9 s | 1 / 0.3 s |
| Jobs returned | 56 | 724 | 52 |
| New / reopened / closed | 8 / 1 / 1 | 5 / 1 / 9 | 52 / 0 / 0 |
| Edited by the employer | 0 | 2 | 0 |
| Rows in `jobs` (open / all) | 56 / 67 | 724 / 944 | 52 / 52 |
| Cached answer | 0.6 MB | 6 MB | 0.8 MB |

**How they got the adapter:** all three through a hand-written entry in
`backend/jobhunt/adapters/overrides.yaml`. Discovery only saw job links on Stripe's and
Commvault's own sites (`Custom (HTML)`, `NEEDS_BROWSER`). A person found the Greenhouse board
behind them, which turned a slow browser scrape into a single request. Zenoti has no discovery
file at all: its CSV row had only a name and a website.

### Zenoti: a normal day

47 known jobs still open, 8 new, 1 reopened, 1 gone.

| Touched | What |
|---|---|
| `companies` id 502 | `status = OK`, `last_job_count = 56`, `last_success_at = 14:17:37` |
| `jobs` | 8 inserted, 48 updated, 1 set to `is_active = 0` |
| `job_events` | 8 `opened`, 1 `reopened`, 1 `closed` |
| `data/cache/http/ce/ce14fb84….json` | The whole Greenhouse answer |
| `data/jobs/zenoti/` | 56 folders rewritten, 1 `job.json` marked closed |

One new job, *Outbound Sales Development Representative*: `jobs.id = 105929`,
`job_id = 8235870003` (Greenhouse's own id), folder `data/jobs/zenoti/8235870003/`:

```
raw_response.json   7,357 bytes   the job exactly as Greenhouse sent it
description.html    5,313 bytes
description.txt     4,444 bytes   the same text without HTML; used by search and matching
job.json           10,940 bytes   all cleaned fields + first/last seen, is_active
```

### Stripe: a big board with edits

The same single request, but 724 jobs and 6 MB. It shows what an **edit** looks like. For
*Fraud Strategist* (`jobs.id = 73552`, `job_id = 8477968`) the new text had a different
`content_hash`, so storage compared the fields and added this `job_events` row:

```json
{"experience_raw": ["8+ years", "6+ years"],
 "description_text": ["5974 characters", "6308 characters"]}
```

The row also got `edited_date = 2026-12-24`, which is what shows the "Updated" badge. Its posting
date did not change.

All 724 folders under `data/jobs/stripe/` were rewritten, although only 8 jobs were new,
reopened or edited: this method always has the full text, so storage always writes it.

### Commvault India: a first scrape

Added from `companies_india_2026-12-24.csv` and scraped for the first time the same evening.
The table was empty for this company, so all 52 jobs were new: 52 `jobs` rows, 52 `opened` events,
52 `new_job_events` rows and 52 new folders under `data/jobs/commvault-india/`.

**Watch out:** Greenhouse cannot filter by country, so these are Commvault's jobs worldwide. The
override notes only 9 of the 52 as clearly in India. `scrape.countries` in `config.yaml` has no
effect on this method.

---

## Method 2, complicated: a list, then details (Workday)

**In plain words:** Workday gives the list 20 jobs at a time and without descriptions. The text
costs one extra request per job, on a host shared with every other Workday company, which refuses
us when we ask too much. So the adapter asks for as little as it can: only jobs in India, and
only text it does not have yet.

```mermaid
flowchart TD
    A["Is a country filter remembered for this board?<br/>data/scrape/workday_filters.json, kept 7 days"] -->|yes| L
    A -->|no| F["1 request: read the board's filters,<br/>pick the India ones, remember them"] --> L
    L["List pages, 20 jobs each, 3 s apart<br/>(pages under 1 h old come from the cache)"] --> Q{"Got every page?"}
    Q -->|"no: refused, or the total changed"| PA["Mark <b>partial</b>: close nothing,<br/>ask for no details, retry later today"]
    Q -->|yes| D{"For each job:<br/>do we need its text?"}
    D -->|"already stored"| LO["Listing only"]
    D -->|"posted over 7 days ago"| LO
    D -->|"new, or no text yet"| G["1 request: the job's detail page"]
    G -->|"refused"| LO
    G -->|ok| FU["Full job"]
    PA --> LO
```

```mermaid
sequenceDiagram
    participant S as scrape.py
    participant DB as jobhunt.db
    participant W as workday.py
    participant P as polite.py
    participant H as wf.wd1.myworkdayjobs.com
    S->>DB: which job ids already have text?
    DB-->>S: known_ids
    S->>W: fetch_jobs(token, known_ids)
    W->>P: POST …/jobs, no filter
    P->>H: request 1 (what filters exist?)
    W->>P: POST …/jobs, India, offset 0, 20, 40, 60
    P->>H: requests 2 to 5 (61 jobs)
    W->>W: 6 known, 9 too old, 46 need text
    loop 46 jobs
        W->>P: GET …/job/…
        P->>H: requests 6 to 51
    end
    W-->>S: 46 full + 15 listing only, complete
```

| | Wells Fargo | Genpact | GE HealthCare |
|---|---|---|---|
| Run | 870 | 879 | 871 |
| Requests / time | 51 / 7 min | 733 / 37 min | 1 / 36 s |
| Jobs returned | 61 | 1,822 | 100 of 164 |
| Text requested / skipped | 46 / 15 | 640 / 1,182 | 0 / 100 |
| New / reopened / closed | 11 / 8 / 21 | 937 / 5 / 315 | 0 / 0 / 0 |
| Complete | yes | yes | **no** |
| Rows in `jobs` (open / all) | 61 / 269 | 1,822 / 2,305 | 177 / 239 |

**How they got the adapter:** discovery alone. It opened each careers page, saw the Workday
address and stored the token in `companies.board_token`, for example
`wf.wd1.myworkdayjobs.com|wf|WellsFargoJobs`. No override and no config file.

### Wells Fargo: a normal day

A normal day after a bad one: both attempts on 2026-12-23 failed with HTTP 429.

| Touched | What |
|---|---|
| `companies` id 550 | `status = OK`, and `last_note` explains the skips: "details skipped: 6 already stored, 9 older than 7 days" |
| `jobs` | 11 inserted, 50 updated, 21 closed |
| `job_events` | 11 `opened`, 8 `reopened`, 21 `closed`, 0 `edited` |
| `data/scrape/workday_filters.json` | The India filter that worked (`locationCountry`), so the next run saves a request |
| `data/cache/http/` | 1 file per answer; the first India page is `8a/8ab0b909….json` |
| `data/jobs/wells-fargo/` | 46 folders written in full, 15 + 21 only `job.json` |

Two details worth understanding:

- **39 jobs "updated" but 0 "edited".** `company_runs.jobs_updated` counts any stored change. The
  previous good run had saved all its jobs from the listing alone; this run filled in the
  missing text. That changes our copy, but the employer edited nothing, so there is no
  `edited` event.
- **A reopened job takes its new date.** *Supply Chain Manager* (`jobs.id = 65290`, `R-588241`)
  was closed, then listed again: `reopened`, `{"posted_date": ["2026-12-10", "2026-12-23"]}`.

### Genpact: a big backlog

Genpact had failed five runs in a row (2026-12-11 to 12-17), each stopped at the same 19-minute
limit and each saving nothing, because a company's jobs are saved only after its fetch ends.
Since 2026-12-23 the time limit doubles for each timeout in a row, so run 879 had room to
finish in 37 minutes.

The 733 requests: 1 to read the filters (58 Indian locations; this board has no country filter),
92 list pages, 640 job pages.

| Touched | What |
|---|---|
| `jobs` | 937 inserted, 885 updated, 315 closed |
| `job_events` | 937 `opened`, 5 `reopened`, 315 `closed` |
| `data/jobs/genpact/` | `job.json` in 2,137 folders (1,822 seen + 315 closed); all files in 944 |
| `data/scrape/new_jobs/run_879.csv` | 937 lines, 0.4 MB |

**Not every new job has text.** 304 of the 937 were posted more than 7 days earlier, so their
text was not requested. Example: *Senior Manager - Record to Report* (`jobs.id = 108532`,
`HIG025935`) is stored with `description_text` empty. Since 2026-12-25,
`workday_catch_up_per_run: 10` in `config.yaml` fetches 10 of these per company and run.

### GE HealthCare: stopped half-way

The board had 164 jobs in India. Three runs tried that day, and none got past job 100:

| Run | Time (UTC) | What happened |
|---|---|---|
| 869 | 16:55 | Bot check on the first request. `FAILED`, no jobs touched |
| 870 | 17:14 | 7 requests: the filters, 5 list pages, then HTTP 429 at job 100. Partial: 100 jobs, 3 of them new |
| 871 | 17:25 | The 5 pages came from the **cache**, so the first real request was for page 6. HTTP 429 again. Partial: the same 100 jobs |

| Touched by run 871 | What |
|---|---|
| `company_runs` | `status = OK`, **`complete = 0`**, `closing_skipped = "adapter result marked partial"` |
| `jobs` | 100 rows: `last_seen_at` only. The other **77 open jobs were not touched**: not seen, but not closed either |
| `job_events`, `new_job_events` | Nothing |
| `data/cache/http/ca/ca30da8b….json` and 4 more | Read, not written |
| `data/jobs/ge-healthcare/` | `job.json` in 100 folders |

The 3 new jobs from run 870 have only what the list says. *Site Planning Designer*
(`jobs.id = 106691`, `R4051629`):

```
raw_response.json     322 bytes   the list entry; "detail" is null
job.json            1,156 bytes   no description.html or description.txt yet
```

**What to remember:** `status = OK` does not mean "everything was read". Check `complete`. After
a partial run the planner tries the company again the same day (two attempts at most, bot checks
not counted), and the cache lets it continue where it stopped.

---

## Method 3, different: read the web pages (generic browser)

**In plain words:** there is no data feed, so the scraper does what a person would do: open the
list, collect the links that look like jobs, turn the page, repeat. Then it opens each job it
does not know yet and reads the structured block (schema.org `JobPosting`) that many sites put in
the page for Google. What a "job link" is and how to turn the page is written in one small
file per company.

```mermaid
flowchart TD
    C[/"custom_configs/{company}.yaml<br/>list_url, job_link_regex, paging"/] --> R{"How does this site<br/>show its list?"}
    R -->|"render_list: false<br/>(SAP)"| H["Plain GET of each page<br/>through PoliteClient, cached"]
    R -->|"page number in the address<br/>(ServiceNow)"| B["Chromium opens<br/>?page=2, ?page=3, …"]
    R -->|"only a Next button<br/>(Jio Platforms)"| K["Chromium clicks Next<br/>in one open page"]
    H & B & K --> L["Collect links matching job_link_regex"]
    L --> E{"Did the list end<br/>the way the config expects?"}
    E -->|no| PA["Mark <b>partial</b>: close nothing"]
    E -->|yes| CO["Complete"]
    PA & CO --> J{"For each link: is its<br/>text already stored?"}
    J -->|yes| LO["Listing only, no request"]
    J -->|no| G["GET the job page, cached 72 h;<br/>read schema.org JobPosting"]
```

```mermaid
sequenceDiagram
    participant S as scrape.py
    participant B as generic_browser.py
    participant Y as custom_configs/servicenow.yaml
    participant C as Chromium (Playwright)
    participant P as polite.py
    participant W as careers.servicenow.com
    S->>B: fetch_jobs(known_urls)
    B->>Y: load_config()
    loop until a page adds no new link
        B->>C: open ?page=N
        C->>W: page + its JavaScript
        C-->>B: finished HTML (not cached)
    end
    B->>B: 1,044 links, none known
    loop each unknown job
        B->>P: GET the job page
        P->>W: request, cached 72 h
        P-->>B: HTML → JobPosting
    end
    B-->>S: jobs + page.html + links to PDFs
```

| | SAP | ServiceNow | Jio Platforms |
|---|---|---|---|
| Run | 862 | 873 | 864 |
| How the list is read | Plain requests, 7 pages | Chromium, 54 pages by address | Chromium, 22 pages by clicking Next |
| Requests / time | 11 / 10 s | 1,101 / 22 min | 347 / 6 min |
| Jobs returned | 84 | 1,044 | 526 |
| Job pages opened | 4 | 1,044 | 319 |
| New / reopened / closed | 2 / 0 / 4 | 1,044 / 0 / 865 | 319 / 0 / 0 |
| Complete | yes | yes | **no** |
| Rows in `jobs` (open / all) | 84 / 114 | 1,044 / 1,942 | 4,569 / 4,569 |

**How they got the adapter:** from the config file alone. Discovery had ended with `BLOCKED`
(SAP), `NEEDS_BROWSER` (ServiceNow) and `FAILED` (Jio), and none of them has an override. As
soon as `custom_configs/{company}.yaml` exists with `type: browser`, `can_handle` says yes.

### SAP: no browser needed

The adapter is called "generic browser", but SAP's list works with plain requests
(`render_list: false`), so Chromium never starts. 7 list pages and 4 job pages took 10 seconds.

The config also tells the adapter where the site prints its total. The page said 84 jobs and 84
links were found, so the list is known to be complete and closing 4 missing jobs was safe.

| Touched | What |
|---|---|
| `jobs` | 2 inserted, 82 updated, 4 closed |
| `job_events` | 2 `opened`, 2 `edited`, 4 `closed` |
| `data/cache/http/` | 11 files: 7 list pages (the first is `1a/1a8073ca….json`) and 4 job pages |
| `data/jobs/sap/` | 4 folders written in full, 84 only `job.json` (80 known + 4 closed) |

One new job, *Business Processes Senior Consultant* (`jobs.id = 106140`). The page address has the
number `744000168860146`, but the page itself names `REF7680C`, and the page's own id wins:
`data/jobs/sap/REF7680C/`. Unlike the API methods there is a fifth file, `page.html` (435 KB), a
copy of the page as it was read.

### ServiceNow: the site changed its ids

Until December the job links looked like `/jobs/744000155345889/…`. ServiceNow then moved to
another system and they became `/jobs/jbr0002194/…`. What followed:

1. **2026-12-06, 12-10, 12-17:** the list page loaded, but no link matched the old
   `job_link_regex`. `FAILED: no links matching …`. Nothing was closed, because a failed fetch
   never reaches storage.
2. **2026-12-23:** the regex in `custom_configs/servicenow.yaml` was changed to accept both forms.
3. **2026-12-24, run 873:** 1,044 jobs, **all "new"**, and 865 old ones **closed**.

| Touched | What |
|---|---|
| `jobs` | 1,044 inserted, 865 set to `is_active = 0` |
| `job_events` | 1,044 `opened`, 865 `closed` |
| `data/jobs/servicenow/` | 1,044 new folders with 5 files each; 865 `job.json` marked closed |
| `data/attachments/` | 2 linked files, stored once and referenced from the jobs |
| `data/cache/http/` | The 1,044 job pages. The Chromium list pages are not cached |

Those are mostly the same postings under new ids:

| | Before | After |
|---|---|---|
| Title | AI Identity Intern | AI Identity Intern |
| `jobs.id` / `job_id` | 29889 / `JB0076577` | 107222 / `JBR0001810` |
| Address | `/jobs/744000161594249/…` | `/jobs/jbr0001810/…` |
| State | closed | open, "first seen 2026-12-24" |

At least 167 title-and-location pairs appear on both sides, and that undercounts, because the
site also changed how it writes some locations. A job is its `(company_name, job_id)`, so new ids
mean new jobs: their history starts again and matching shows them as new.

### Jio Platforms: never sees the whole list

The list has no page addresses, only a **Next** button. The config names the button, the
page-size menu (set to 25) and the sign of the last page: a *disabled* Next button.

In run 864 the button disappeared after 22 pages without ever being shown as disabled. The adapter
cannot tell whether that was the end or a page that broke, so it reports partial.

| Touched | What |
|---|---|
| `company_runs` | `status = OK`, `complete = 0`, `closing_skipped = "adapter result marked partial"` |
| `jobs` | 319 inserted, 207 `last_seen_at` only, **none closed** |
| `job_events` | 319 `opened` |
| `data/jobs/jio-platforms/` | 319 new folders, 207 only `job.json` |
| `data/attachments/` | 5 fraud-alert PDFs (English, Hindi, Marathi, …) linked from every job, stored once. Example: `97/9790a33e….pdf` |

One new job, *Area Business Head ( 88019129 )* (`jobs.id = 106268`): the address has only an
encrypted id, so `title_id_regex` in the config takes `88019129` from the title.

**The consequence:** every run since 2026-12-11 was partial, and no run has ever closed a Jio
job. Of its 4,569 "open" jobs, this run saw 526. Many of the rest are probably gone, but the
system does not guess. Jio's open count is an upper limit, not a real number.

---

## Which files and tables, side by side

✎ = written, 👁 = only read, — = not used.

| | Easy (Greenhouse) | Complicated (Workday) | Different (browser) |
|---|---|---|---|
| `adapters/overrides.yaml` | 👁 platform, token | 👁 only if the company has an entry | 👁 only if the company has an entry |
| `adapters/custom_configs/{company}.yaml` | — | — | 👁 required |
| `config.yaml` | 👁 delays, cache hours | 👁 also countries, detail window | 👁 delays, cache hours |
| `data/scrape/workday_filters.json` | — | ✎ 👁 | — |
| `data/scrape/host_cooldowns.json` | ✎ when throttled | ✎ when throttled (often) 👁 | ✎ when throttled |
| `data/cache/http/` | ✎ 1 file | ✎ 👁 one per list page and job | ✎ 👁 plain requests only, not Chromium pages |
| `data/jobs/…/raw_response.json` | ✎ every job, every run | ✎ new jobs and jobs whose text was read | ✎ jobs whose page was read |
| `data/jobs/…/page.html` | — | — | ✎ jobs whose page was read |
| `data/attachments/` | — | — | ✎ PDFs, Word and text files linked from the page |
| `jobs`, `job_events`, `new_job_events` | ✎ | ✎ | ✎ |
| `company_runs`, `companies`, `scrape_runs` | ✎ | ✎ | ✎ |
| `run_errors` | ✎ on failure | ✎ on failure | ✎ on failure |

---

## Remember for later

1. **Look for an API before writing a browser config.** Stripe and Commvault looked like browser
   sites; both had a one-request Greenhouse board behind them.
2. **`OK` and `complete` are different things.** A company can be `OK` every day and still never
   have a job closed (Jio), or miss 64 jobs (GE HealthCare).
3. **A large "new" together with a large "closed" usually means the ids changed**, not that the
   company replaced its jobs (ServiceNow). The safety rule only blocks closing when fewer than
   half as many jobs come back, so it does not catch this.
4. **"Updated" counts our copy; "edited" counts the employer.** Use `job_events` for the second.
   It starts on 2026-12-24; older jobs have no `opened` row.
5. **A missing description is normal** for Workday jobs that are old or were seen while the host
   refused us. It is stored as empty, never guessed.
6. **When a site changes, fix the config file and nothing else.** A failed run leaves the old jobs
   as they were.

## Check any company yourself

Read-only, from the repo root. Put the company's name in both queries:

```sql
-- sqlite3 -readonly data/jobhunt.db
-- 1. How did its last runs go?
SELECT r.run_id, r.adapter, r.status, r.complete, r.jobs, r.jobs_new, r.jobs_closed,
       r.jobs_listing_only, r.requests, r.duration_s, r.closing_skipped, r.error
FROM company_runs r JOIN companies c ON c.id = r.company_id
WHERE c.name = 'Zenoti' ORDER BY r.id DESC LIMIT 5;

-- 2. What happened to its jobs, and where are their files?
SELECT e.run_id, e.kind, j.id, j.job_id, j.role_title, e.changes, j.files_dir
FROM job_events e JOIN jobs j ON j.id = e.job_pk
WHERE j.company_name = 'Zenoti' ORDER BY e.id DESC LIMIT 20;
```
