# Workflow 2: what happens when the schedule fires

**In short:** inside the API process a clock ticks once a minute. Each tick first rescues
scrapes whose process died, then, if it is inside the daily window, asks the planner for the
next small batch ("chunk") of companies for each idle lane and starts a separate scrape process
for it. That process reads each company's jobs through its adapter, saves them, records a
checkpoint per company, and writes progress files the console polls.

Prerequisites: the API is running (`make backend` or `make dev`), `.env` has
`JOBHUNT_SCHEDULER_ENABLED=true`, and `config.yaml` has a `schedule` window. Without the API,
nothing is scheduled: the clock lives inside it.

---

## View A: the process in plain language

```mermaid
flowchart TD
    T(["Every minute, and once at API start-up"]) --> R
    R["<b>1. Rescue</b><br/>Is any scrape marked 'running' whose process is gone?<br/>→ mark it interrupted and restart it with only<br/>the companies it had not finished.<br/>Is any match run dead? → mark it failed."] --> W
    W{"<b>2. Inside the window?</b><br/>09:00–18:00 New York time"} -->|no| Z(["wait for the next minute"])
    W -->|yes| L
    L["<b>3. For each lane</b> (fast, then slow)<br/>Is this lane already busy, or is a manual scrape running?"] -->|busy| Z
    L -->|idle| P
    P["<b>4. Plan</b><br/>rank every company that has an adapter;<br/>skip: paused by you, done today, tried twice today,<br/>failing (back off), blocked (weekly),<br/>host cooling down after refusing us"] --> C
    C["<b>5. Cut a chunk</b><br/>take companies from the top of the list until<br/>~10 minutes of work for that lane (max 25)"] -->|empty| Z
    C --> S
    S["<b>6. Start a scrape process</b> for the chunk<br/>(separate program, survives API restarts)"] --> E
    E["<b>7. For each company, several at once</b><br/>pick the adapter → read the job list (politely) →<br/>clean every job → download attached JDs →<br/>save: new / changed / unchanged / reopened / closed"] --> K
    E -->|"its host only answers<br/>with bot checks"| DF["<b>Put off</b><br/>not contacted, nothing recorded,<br/>still due"]
    DF --> F
    K["<b>8. Checkpoint the company</b><br/>'done for this run', its status, counts and errors"] --> E
    K --> F["<b>9. Finish the chunk</b><br/>mark the run done, write the new-jobs CSV<br/>and the coverage CSV"]
    F --> Z
    E -.every second.-> V["Live progress file<br/>(the Live scrape page reads it)"]
```

Things worth knowing about this picture:

- **Two lanes run side by side.** `fast` scrapes 8 companies at once, `slow` 4. Workday and
  browser-driven sites, and anything that usually takes 2 minutes or more, go to `slow`, so one
  70-minute Workday board never holds up forty quick Greenhouse boards.
- **A chunk is short on purpose** (about 10 minutes of estimated work). When it ends, the next
  tick plans the next chunk from fresh history, so a company that just failed or a host that
  just started rate-limiting is taken into account within a minute.
- **The window end is soft.** A chunk that is running finishes; nothing new starts. Companies
  not reached are more stale tomorrow, so they move up.
- **A manual scrape** (the Companies page button or `POST /scrape`) runs alone: it is refused
  while anything is running, and while it runs both lanes wait.

### How the planner orders companies

[Page 7](7-scrape-planner.md) covers the planner on its own, with a real day and how to explain gaps.

Every company with an adapter is either skipped (with a reason) or put in a group. Lower
groups run first; inside a group, the company that has gone longest without a success first.

| Group | Who |
|---|---|
| −1 | Overdue: no success for over 48 h, including companies that never succeeded |
| 0 | Last run OK and usually under 2 minutes |
| 1 | Last run OK but usually 2 minutes or more |
| 2 | Last run failed (timeout, 429, 5xx…), or a Workday board whose paging did not finish |

A company with no success for over 24 h moves up one group. Inside a group, companies that got a
bot check today go after those that did not. The scrape process then starts them in this order.

A company is skipped for the first of these reasons that applies:

1. **Paused**: listed in `adapters/paused.yaml`, with the reason.
2. **Blocked**: status `BLOCKED` and tried in the last 7 days.
3. **Done today**: already `OK` today (except a Workday board whose paging did not finish).
4. **Six bot checks today.**
5. **Two other attempts today.** Bot checks do not count here.
6. **Backing off**: two or more failures in a row. Wait 1, 2, 4… days, at most 7. A 429 or a bot
   check does not count as a failure, and after a connection error the wait is at most 1 day.
7. **Host cooling down**: a host it uses refused us recently.

### When a shared host refuses us

Hundreds of employers share one Workday host, so one refusal concerns all of them. There are two
kinds, and they are handled differently ([polite.py](../code/backend/jobhunt/crawl/polite.md)):

| | Rate limit (429/503) | Bot check (a Cloudflare "are you a browser?" page, sent as 429) |
|---|---|---|
| Meaning | "Too fast" | "Prove you are a browser". Waiting does not clear it, and it is never bypassed |
| During the run | Pause the host, then double the delay between requests | One 30 s pause, normal delay, no retry |
| After several | The same again | After 4 in a row the run stops contacting the host, and companies not reached yet are **put off** (`DEFERRED`) |
| The scheduler keeps away for | At least 30 minutes | 1 hour, once there were 4 in a row |
| The company's record | `FAILED: … HTTP 429` | `FAILED: … bot check`. Put-off companies get no record at all |

---

## View B: which file calls which (frontend ↔ API ↔ worker)

```mermaid
flowchart TD
    subgraph browser["Browser: admin console (frontend/src)"]
        APP["App.tsx header<br/>GET /scrape every 15 s"]
        COMP["pages/Companies.tsx<br/>GET /companies, GET /schedule,<br/>GET /scrape (3 s while running),<br/>POST /scrape (Scrape button),<br/>GET /runs, GET /runs/{id}"]
        LIVE["pages/LiveScrape.tsx<br/>GET /scrape/live?run_id= (every 2 s while running),<br/>GET /runs?kind=scrape"]
        HEALTH["pages/ScrapeHealth.tsx<br/>GET /analytics/scrape"]
        API_TS["lib/api.ts api() / send()<br/>prefixes /api"]
    end
    APP & COMP & LIVE & HEALTH --> API_TS
    API_TS -->|"HTTP /api/…<br/>Vite proxy strips /api"| MAIN

    subgraph apiproc["API process: uvicorn jobhunt.main:app"]
        MAIN["main.py<br/>lifespan: scheduler.start(), match recovery;<br/>include_router(admin, scrape_health, …)"]
        ADMIN["api/admin.py<br/>/companies /runs /scrape /scrape/live /schedule"]
        SH["api/scrape_health.py<br/>/analytics/scrape"]
        SCHED["api/scheduler.py<br/>_make_tick() every 60 s:<br/>_recover() then _tick()"]
        PLANNER["planner.py<br/>plan(), next_chunk()"]
        PAUSE["adapters/runner.py paused()<br/>adapters/paused.yaml"]
        PLANNER --> PAUSE
        LAUNCH["api/launcher.py<br/>recover(), lane_busy(), start(), cancel()"]
        MLAUNCH["matching/launcher.py recover()"]
        LIVEPY["live.py read_snapshot(), from_log()"]
        MAIN --> ADMIN & SH & SCHED
        SCHED --> LAUNCH
        SCHED --> MLAUNCH
        SCHED --> PLANNER
        ADMIN --> LAUNCH
        ADMIN --> LIVEPY
        ADMIN --> PLANNER
        LAUNCH --> CP1["checkpoint.py<br/>is_alive(), mark_orphans(), resume_targets()"]
    end

    LAUNCH ==>|"spawn: python -m jobhunt.scrape --exact --company … --scope 'auto fast: …'<br/>(own OS session; output → data/scrape/api_scrape.log)"| SCRAPE

    subgraph worker["Scrape process: python -m jobhunt.scrape"]
        SCRAPE["scrape.py<br/>run() → _run() → _scrape_all() → run_company()"]
        CP2["checkpoint.py<br/>create_run() / claim(), heartbeat, record_company(), finish()"]
        RUNNER["adapters/runner.py company_ref()"]
        REG["adapters/registry.py adapter_for()"]
        ADP["adapters/&lt;platform&gt;.py<br/>fetch_jobs() → normalize()"]
        BASE["adapters/base.py finalize_job()"]
        POL["crawl/polite.py PoliteClient<br/>delay per domain, cache, retries"]
        COOL["crawl/cooldowns.py"]
        STORE["storage.py persist_company()"]
        LIVEW["live.py LiveProgress<br/>+ crawl/progress.py"]
        REP["reports.py, run_history.py"]
        SCRAPE --> CP2
        SCRAPE --> RUNNER --> REG --> ADP
        ADP --> POL --> COOL
        SCRAPE --> BASE
        SCRAPE --> STORE
        SCRAPE --> LIVEW
        SCRAPE --> REP
    end
```

Reading it as a sequence, for one chunk:

1. `scheduler._tick()` → `launcher.lane_busy(session, "fast")` → `None` (idle).
2. `scheduler.next_chunk(window, now, "fast")` → `planner.plan()` → `planner.next_chunk()` with a
   budget of 10 min × 8 = 80 company-minutes, at most 25 companies.
3. `launcher.start(trigger="schedule", companies=[…], scope="auto fast: 25 companies, ~5 min",
   concurrency=8, lane="fast")` spawns `python -m jobhunt.scrape --exact --company A --company B …`.
4. In the child, `scrape.run()` → `checkpoint.create_run()` (the `scrape_runs` row, with the
   planned company ids, in the planner's order) → `_scrape_all()` with a semaphore of 8.
5. Per company, `run_company()`: `company_ref()` → `adapter_for()` → `adapter.fetch_jobs()` with
   a time limit of 3× its usual duration (at least 10 min, doubled for each timeout in a row, at
   most 3 h) → `normalize()` + `finalize_job()` → attachments → `storage.persist_company()` → `checkpoint.record_company()`.
6. `finish_run()` → run `done`, `reports.write_new_jobs_csv()`, `reports.write_coverage_csv()`.

Meanwhile the console only reads: the scrape process never talks to the API, and the API never
scrapes. They meet in the database and in the live progress file.

---

## View C: what is written, handed over and stored

```mermaid
flowchart LR
    subgraph inputs["Read to plan"]
        CFG[/"config.yaml schedule"/]
        CO[("companies")]
        CR[("company_runs")]
        HC[/"data/scrape/host_cooldowns.json"/]
        PZ[/"adapters/paused.yaml, overrides.yaml<br/>(read once, at API start-up)"/]
    end
    CFG & CO & CR & HC & PZ --> PLAN["planner (in the API)"]
    PLAN -->|"company names, lane, scope"| WK["scrape process"]

    SITE(("careers site / ATS API")) -->|"JSON / HTML"| PC["PoliteClient"]
    PC <-->|"bodies + ETag / Last-Modified<br/>(listings 1 h, details 72 h)"| HTTP[/"data/cache/http/"/]
    PC -->|"429/503 → keep away 30 min;<br/>4 bot checks in a row → 1 h"| HC
    PC --> WK

    WK -->|"create_run: planned ids, options, pid, host"| SR[("scrape_runs")]
    WK -->|"every 30 s: heartbeat_at"| SR
    WK -->|"upsert on (company_name, job_id):<br/>fields, content_hash, is_active,<br/>first/last_seen_at, updated_at, edited_date"| JOBS[("jobs<br/>(+ jobs_fts via triggers)")]
    WK -->|"first time a job is seen"| NJE[("new_job_events")]
    WK -->|"opened / edited / closed / reopened,<br/>with the fields that changed"| JE[("job_events")]
    WK <-->|"country filter per Workday board, 7 days"| WF[/"data/scrape/workday_filters.json"/]
    WK -->|"job.json, description.txt/.html,<br/>raw_response.json, page.html"| JF[/"data/jobs/company-slug/job-id/"/]
    WK -->|"attached JD files, one copy per file"| ATT[/"data/attachments/"/]
    WK -->|"checkpoint per company:<br/>status, counts, duration, requests, error"| CR2[("company_runs")]
    WK -->|"adapter_tag, status, error, last_note,<br/>last_run_at, last_success_at, last_job_count"| CO2[("companies")]
    WK -->|"run totals"| SR
    WK -->|"non-OK companies"| RE[("run_errors")]
    WK -->|"every second"| LIVEF[/"data/scrape/live/run_id.json"/]
    WK -->|"one line per company"| LOG[/"data/scrape/scrape.log"/]
    WK -->|"at the end"| CSV1[/"data/scrape/new_jobs/run_id.csv"/]
    WK -->|"at the end, all companies"| CSV2[/"data/discovery/adapter_coverage.csv"/]

    LIVEF --> UI["console pages"]
    SR & CR2 & CO2 & JOBS & JE & RE --> UI
    JOBS -->|"GET /feed/jobs ordered by (updated_at, id)"| EXT["outside service"]
```

### What each write means

| Where | What changes | When |
|---|---|---|
| `scrape_runs` | New row `status = running`, `trigger = schedule`, `scope = auto <lane>: …`, `planned` = company ids, `options` = concurrency and cache TTL, `pid`, `host` | At start |
| `scrape_runs.heartbeat_at` | Now | Every 30 s and at each checkpoint |
| `jobs` | **New**: inserted, `first_seen_at`, `updated_at`. **Changed** (different `content_hash`): fields and `updated_at`. **Unchanged**: only `last_seen_at`. **Reopened**: `is_active = true`, `updated_at`. **Missing**: `is_active = false`, `updated_at`, but only after a complete fetch that did not collapse below half of the active jobs | Per company, one transaction |
| `new_job_events` | One row per job the first time it is ever seen, with the run id | Same transaction |
| `job_events` | The job's history: `opened`, `edited` (by the employer, with before and after), `closed`, `reopened`. Only ever added to; starts 2026-12-24 | Same transaction |
| `jobs.edited_date` | The day the employer last edited the open posting; shows the "Updated" badge | Same transaction |
| `data/jobs/{slug}/{job}/` | All files, when this run read the job's text. Only `job.json`, when the job was just seen in the list or closed | Same step |
| `company_runs` | One row: adapter, status, jobs, new, closed, listing-only, complete or partial, duration, requests, error. **This row is the checkpoint** | The moment the company finishes |
| `companies` | Latest outcome (status, error, note, last run, last success, job count) | Same transaction as the checkpoint. Not touched for a put-off company |
| `run_errors` | `FAILED: …` / `BLOCKED: …` with the URL | Same transaction, non-OK only |
| `scrape_runs` totals | `companies_ok/failed`, `jobs_seen/new/updated/closed` incremented | Same transaction |
| `scrape_runs.status` | `done`, or `interrupted` (stopped), `failed` (crashed), `cancelled` (by you) | At the end |
| `host_cooldowns.json` | A host that answered 429/503 is left alone for at least 30 minutes; after 4 bot checks in a row, for 1 hour | When it happens |
| `workday_filters.json` | The country filter that worked for each Workday board, so the next run saves a request | Workday companies only |

### What the console shows, and from where

| Page | Shows | Reads |
|---|---|---|
| Header (every page) | A pulsing blue dot next to "Live scrape" while anything runs | `GET /scrape` → live child or a live `scrape_runs` row |
| Companies | Every company with status, adapter, active jobs, last success, error; the schedule box (window, next run, due now, skipped reasons, next up per lane); recent runs | `GET /companies`, `GET /schedule` (calls the planner), `GET /runs` |
| Live scrape | Companies in flight with their stage and request count, finished companies with new/closed counts, and a "Put off (site refusing)" count | `GET /scrape/live` → `data/scrape/live/run_{id}.json`; for old runs rebuilt from `scrape.log` |
| Scrape health | Day-by-day outcomes, regressions, recoveries, per-company 7-day history; how many companies are paused, and which have open jobs without a description | `GET /analytics/scrape` → `company_runs`, `jobs`, `paused.yaml` |
| Jobs | The jobs themselves; "new since last visit" | `GET /jobs` → `jobs` (+ `jobs_fts` for search) |
| Job detail | One job, with its "Updated" badge and its history | `GET /jobs/{id}` → `jobs`; `GET /jobs/{id}/history` → `job_events` |

---

## When things go wrong mid-run

| Event | What the tick does |
|---|---|
| Scrape process killed, crashed, laptop shut down | Next tick: pid gone → run `interrupted` → relaunched with `--resume <id>`. `checkpoint.claim` computes *planned − companies with a `company_runs` row* and scrapes only those. Up to 5 automatic resumes, within 48 h |
| API restarted (including `--reload` after a code edit) | Nothing: the scrape runs in its own OS session and keeps going |
| Laptop asleep | The process is paused; the pid check says it is alive, so it is not resumed twice. It continues after wake |
| A company hangs or is too big | Its time limit (3× its usual time, 10 min to 3 h) stops it; it is `FAILED` with "stopped after N min", nothing of it is saved, and the rest of the chunk continues. The limit doubles for each timeout in a row, so a big backlog gets through in the end (Genpact, [page 6](6-scrape-methods.md#genpact-a-big-backlog)) |
| A host says 429/503 | That host is paused (Retry-After, else 30/60/120 s), its delay doubles for the rest of the run, and the planner leaves it alone for at least 30 minutes. Workday requests are not retried in the same run |
| A host sends bot checks | See [above](#when-a-shared-host-refuses-us). After 4 in a row, companies on that host that were not reached yet are put off and stay due |
| You cancel (`POST /runs/{id}/cancel`) | Marked `cancelled` first, then SIGTERM; never resumed |

The company that was in flight when a process died is scraped again on resume. That is safe:
jobs are upserted on `(company_name, job_id)`, each company is saved in one transaction, and a
job already in `new_job_events` is not "new" twice.
