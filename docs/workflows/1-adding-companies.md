# Workflow 1: adding companies to the scrape list

**In short:** you put a company in a CSV file, `seed` copies it into the `companies` table,
`discover` visits its careers site to find out which job platform it uses, a person fixes
what discovery got wrong (triage), and from then on the scheduler picks it up by itself as
soon as an adapter can handle it. There is no separate "schedule" to register it in: the queue is
worked out every minute from the `companies` table and each company's run history.

---

## Step 0: the input CSV

Company lists live in `data/input/`. Today there are four files:

| File | Rows | What it is |
|---|---|---|
| `companies.csv` | 500 | The original list. `make seed` reads this one by default (`JOBHUNT_INPUT_CSV`) |
| `companies_extra.csv` | 44 | Companies added on request on 2026-11-29 (only name, sector, focus, website filled) |
| `companies_regions_2026-11-30.csv` | 194 | Companies added by region research (Bengaluru, Hyderabad, …), with an extra `regions` column |
| `companies_india_2026-12-24.csv` | 894 | Employers in India across all fields, from NSE's listed-company files, the RBI and IRDAI lists, plus well-known private and multinational employers. Extra columns `official_source`, `official_name`, `nse_symbol`, `nse_industry`, `india_jobs_seen` (not read by code; empty `official_source` = added as a known employer). `BOARD_VERIFIED` rows with India jobs are registered in `overrides.yaml` |

Every file has the same header (the regions file adds `regions` at the end). Only
`company_name` is required. The columns, and **whether any code reads them**:

| Column | Meaning | Read by code? |
|---|---|---|
| `company_name` | The company's name. **This is its identity**: seed matches rows to companies by exact name | Yes: seed, discover, overrides, manual import |
| `sector` | Industry group, for example "Fintech and financial infrastructure" | Yes: seed → `companies.sector` (shown in the console, analytics) |
| `technology_focus` | One line on what the company builds | Yes: seed → `companies.technology_focus` |
| `website` | Home page. Discovery starts here when `careers_url` is empty | Yes: seed → `companies.website` |
| `careers_url` | The careers page discovery should open first | Yes: seed → `companies.careers_url`, **only if the company has none yet** |
| `api_endpoint` | A jobs API URL someone found by hand | Yes: seed → `csv_api_endpoint`; discovery tests it |
| `http_method`, `request_body` | How to call `api_endpoint` (GET/POST and a JSON body) | Yes: discovery, when it tests the endpoint |
| `ats_platform` | The platform the researcher *believes* the company uses (Greenhouse, Workday, Custom, Unknown…) | Yes: seed → `csv_platform`; discovery probes it and reports a `correction` when the live site disagrees |
| `ats_board_token` | The company's account name on that platform (for example `razorpaysoftwareprivatelimited` on Greenhouse) | Yes: seed → `csv_board_token`; discovery probes it |
| `verification_status`, `confidence`, `notes` | How sure the researcher was, and free notes | Stored only (`csv_verification_status`, `csv_confidence`, `csv_notes`) |
| `careers_url_status`, `auth_required`, `response_format`, `pagination`, `fetch_difficulty`, `recommended_fetch_method`, `research_status`, `source_url`, `regions` | Research notes | **No.** Nothing reads them; they are for people |

What the CSV says is kept in `csv_*` columns and never mixed with what discovery found, so you
can always compare "what we were told" with "what the site really runs".

**To add companies:** write a new CSV with the same header in `data/input/` (a name is enough;
a careers URL makes discovery much more reliable). The `regions` column is not read, so the
country a company is scraped for comes from `config.yaml` (`scrape.countries`), not from the CSV.

---

## View A: the process in plain language

```mermaid
flowchart TD
    A["<b>1. Write the company in a CSV</b><br/>name, website, careers page,<br/>the platform you think it uses"] --> B
    B["<b>2. Seed</b><br/>copy each row into the companies list<br/>(new name = new company; known name = refresh its details)"] --> C
    C["<b>3. Discover</b><br/>open the careers site in a real browser,<br/>see which job platform it uses<br/>and how its jobs can be read"] --> D{"What did<br/>discovery find?"}
    D -->|"a known platform<br/>with its account name"| OK["status OK"]
    D -->|"jobs on the page,<br/>but no data feed"| NB["status NEEDS_BROWSER"]
    D -->|"bot wall, captcha,<br/>login"| BL["status BLOCKED"]
    D -->|"no jobs / no careers page /<br/>only LinkedIn-type links"| NO["FAILED, NO_CAREERS_PAGE,<br/>EXTERNAL_BOARD_ONLY"]
    OK --> E
    NB --> T
    BL --> T
    NO --> T
    T["<b>4. Triage (by a person)</b><br/>look at the site, then either<br/>• correct platform / account in overrides.yaml<br/>• write a small per-company config file<br/>• accept that it cannot be scraped"] --> E
    E{"<b>5. Can an adapter<br/>read this company?</b>"} -->|yes| F["<b>6. It is in the queue</b><br/>the next scheduler tick sees a company<br/>that has never succeeded and puts it<br/>at the front of its lane"]
    E -->|no| G["Not scheduled.<br/>Shown as NO_ADAPTER in reports"]
```

Why the steps are split this way:

- **Seed** is quick and safe to repeat. It never touches what discovery found.
- **Discover** is slow (a real browser, up to 4 pages and 5 minutes per company), so it runs on
  demand, not on every scrape, and caches its answer for 7 days.
- **Triage** exists because discovery only records what it can prove. When a careers page embeds
  another vendor's widget, hides behind a bot wall, or lists jobs as plain links, a person has
  to look. The fix is written to a file with the evidence, not into the database, so a later
  discovery run cannot silently undo it.
- **The scheduler needs no registration.** It asks "which companies have an adapter?" every
  minute, so a company joins the queue the moment the answer becomes yes.

---

## View B: which file calls which

All of this is command-line work; the API and the console are not involved until the scheduler
(workflow 2) takes over.

```mermaid
flowchart TD
    subgraph you["You, in a terminal"]
        M1["make seed<br/>or: cd backend && uv run python -m jobhunt.seed ../data/input/new.csv"]
        M2["make discover ARGS='--input-csv ../data/input/new.csv'"]
        M3["uv run python -m jobhunt.tools.inspect_site render URL"]
        M4["uv run python -m jobhunt.adapters.gen_browser_configs"]
        M5["edit adapters/overrides.yaml<br/>or adapters/custom_configs/slug.yaml"]
    end

    M1 --> SEED["seed.py<br/>seed_companies()"]
    SEED --> UTIL["util.py slugify()"]
    SEED --> DB1[("companies")]

    M2 --> DISC["discover.py<br/>run() → discover_company() → _decide()"]
    DISC --> BR["discovery/browser.py<br/>visit(): headless Chromium"]
    DISC --> PL["discovery/platforms.py<br/>detect_signals(): which ATS?"]
    DISC --> PR["discovery/probes.py<br/>one API call to confirm the token"]
    DISC --> JJ["discovery/jobjson.py<br/>does this JSON look like jobs?"]
    BR --> POL["crawl/polite.py PoliteClient"]
    PR --> POL
    DISC --> WO["discover.py write_outputs()"]
    WO --> DB2[("companies<br/>discovery columns")]

    M3 --> INS["tools/inspect_site.py"] --> POL
    M4 --> GEN["adapters/gen_browser_configs.py"] --> CFG
    M5 --> OV[/"adapters/overrides.yaml"/]
    M5 --> CFG[/"adapters/custom_configs/slug.yaml"/]

    subgraph decide["How the scheduler later decides 'is there an adapter?'"]
        PLAN["planner.py plan()"] --> RUN["adapters/runner.py company_ref()<br/>DB values + overrides.yaml on top"]
        RUN --> REG["adapters/registry.py adapter_for()<br/>asks each adapter can_handle(), in priority order"]
        REG --> AD["greenhouse.py, workday.py, … (priority 0)<br/>custom_json.py, html_cards.py, html_table.py (5)<br/>generic_browser.py (10)"]
    end
    OV -.read by.-> RUN
    CFG -.read by.-> AD
    DB2 -.read by.-> PLAN
```

How `can_handle` decides, for the common cases:

| Adapter | Says yes when |
|---|---|
| A platform adapter such as [greenhouse.py](../code/backend/jobhunt/adapters/greenhouse.md), [workday.py](../code/backend/jobhunt/adapters/workday.md), [darwinbox.py](../code/backend/jobhunt/adapters/darwinbox.md) | `platform` is that platform **and** `board_token` is set (after overrides) |
| [custom_json.py](../code/backend/jobhunt/adapters/custom_json.md) | `custom_configs/{slug}.yaml` exists with `type: json` |
| [html_cards.py](../code/backend/jobhunt/adapters/html_cards.md), [html_table.py](../code/backend/jobhunt/adapters/html_table.md) | a config with `type: cards` / `type: table` |
| [generic_browser.py](../code/backend/jobhunt/adapters/generic_browser.md) | a config with `type: browser` |

`platform` and `board_token` come from discovery (`companies.detected_platform`,
`companies.board_token`) unless [overrides.yaml](../code/backend/jobhunt/adapters/overrides.md)
sets them. Note that `companies.status` is **not** part of this test: a company whose discovery
status is `FAILED` is still scheduled if an override or a config file gives it an adapter.

---

## View C: data handed over and where it is stored

```mermaid
flowchart LR
    CSV[/"data/input/*.csv"/] -->|"one row per company"| SEED["seed.py"]
    SEED -->|"name, slug, sector, focus, website,<br/>careers_url (only if empty), csv_* claims"| CO[("companies")]

    CO -->|"careers_url / website,<br/>csv_platform, csv_board_token, csv_api_endpoint"| DISC["discover.py"]
    CSV -->|"http_method, request_body"| DISC
    WEB(("careers site,<br/>ATS APIs")) -->|"pages, network calls"| DISC

    DISC -->|"full result per company<br/>(the 7-day cache)"| RAW[/"data/discovery/raw/slug.json"/]
    DISC -->|"job-like JSON calls seen"| NET[/"data/discovery/network/slug.json"/]
    DISC -->|"page HTML"| PAGES[/"data/cache/pages/slug/pN.html"/]
    RAW -->|"write_outputs()"| CO2[("companies<br/>detected_platform, board_token,<br/>api_endpoint, evidence, adapter_tag,<br/>status, error, correction, checked_at")]
    RAW --> DRCSV[/"data/discovery/discovery_results.csv"/]
    DISC -->|"one kind='discover' row,<br/>one error row per non-OK company"| SR[("scrape_runs, run_errors")]

    PAGES -->|"gen_browser_configs drafts"| CFG[/"backend/jobhunt/adapters/custom_configs/slug.yaml"/]
    PERSON(("you, triaging")) --> OV[/"backend/jobhunt/adapters/overrides.yaml"/]
    PERSON --> CFG

    CO2 --> Q{{"planner.plan(), every minute<br/>(nothing stored: computed)"}}
    OV --> Q
    CFG --> Q
    CR[("company_runs<br/>(empty for a new company)")] --> Q
```

| Output | Location | Written by | Used for |
|---|---|---|---|
| Company row | `companies` in `data/jobhunt.db` | seed (identity, CSV claims), discover (live findings), every scrape checkpoint (latest outcome) | Everything |
| Discovery result | `data/discovery/raw/{slug}.json` | discover | Cache (reused for 7 days), rebuilding outputs with `--report-only` |
| Captured network calls | `data/discovery/network/{slug}.json` | discover | Writing a `type: json` config by hand |
| Page HTML | `data/cache/pages/{slug}/p0.html …` | discover | `gen_browser_configs` drafts `type: browser` configs from it |
| Discovery report | `data/discovery/discovery_results.csv`, `discovery.log` | discover | Reading results in a spreadsheet |
| Corrections | `backend/jobhunt/adapters/overrides.yaml` | you (triage), with an `evidence` text | Overrides platform, token, endpoint, careers URL |
| Per-company reader | `backend/jobhunt/adapters/custom_configs/{slug}.yaml` | you, or drafted by `gen_browser_configs` | `custom_json`, `html_cards`, `html_table`, `generic_browser` adapters |
| Run record | `scrape_runs` (`kind = 'discover'`), `run_errors` | discover | Runs page in the console |

---

## Step by step: what to run

1. **Seed.** `make seed` reads only `companies.csv`. For any other file:
   `cd backend && uv run python -m jobhunt.seed ../data/input/new.csv`.
   It prints `companies: N created, M updated`.
2. **Discover only the new ones.**
   `make discover ARGS="--input-csv ../data/input/new.csv"`. `--input-csv` limits discovery to
   the names in that file and updates only those companies' rows. Add `--refresh` to ignore the
   7-day cache, or `--company "Name"` for one company.
3. **Read the outcome.** The Companies page in the console, or
   `data/discovery/discovery_results.csv`: `status`, `detected_platform`, `board_token`,
   `error`, and `correction` (where the CSV and the live site disagree).
4. **Triage what is not `OK`.**

   | Status | Usual fix |
   |---|---|
   | `OK` | Nothing. If the platform has an adapter, it is in the queue |
   | `NEEDS_BROWSER`, platform `Custom (HTML)` | Run `gen_browser_configs` to draft a `type: browser` config, then check its `list_url` and `job_link_regex` by hand. Or find a JSON feed with `inspect_site render` and write a `type: json` config |
   | `FAILED` with a wrong token, or the site embeds another vendor | An `overrides.yaml` entry with `platform`, `board_token` and `evidence` |
   | `BLOCKED` | Look for the same jobs on a public board and add an override. If there is none, leave it: the planner retries it once a week. For Darwinbox there is the manual browser import (see [Tata 1mg](3-worked-examples.md#example-4-tata-1mg-blocked-darwinbox)) |
   | `NO_CAREERS_PAGE`, `EXTERNAL_BOARD_ONLY` | Find the real careers URL and add it as an override `careers_url`, or accept it |

5. **Check an adapter now answers yes.** The surest check is a one-company manual scrape:
   `make scrape ARGS="--company 'Name' --exact"`. It ends `NO_ADAPTER` if no adapter matched.
   Inside the window, the schedule box on the Companies page (`GET /schedule`) also lists the
   company under "next up" as `overdue (never run …)`. Edits to `overrides.yaml` reach the
   scheduler only after the API restarts (see [edge cases](5-edge-cases.md)).
6. **Nothing else.** The next tick inside the scheduling window plans the company (workflow 2).

### How a new company enters the queue, and which lane

The planner ([planner.py](../code/backend/jobhunt/planner.md)) runs inside every tick and on
`GET /schedule`. For a company that has an adapter but has never succeeded:

- `last_success_at` is empty, so it counts as 10,000 hours stale: **group −1, "overdue"**,
  which runs ahead of every healthy company.
- It has no run history, so its estimated duration is the default **60 seconds**.
- **Lane:** `slow` if the adapter is `workday` or `generic_browser`, otherwise `fast` (60 s is
  under the 120 s "slow" line). After a few runs the lane follows its real median duration.

### Where "the schedule" is stored

There is no schedule table. The queue is recomputed every minute from:

| Input | Where |
|---|---|
| Window, time zone, chunk size | `config.yaml` → `schedule` (09:00–18:00 America/New_York, 10-minute chunks, at most 25 companies) |
| Queue on or off | `.env` → `JOBHUNT_SCHEDULER_ENABLED=true` |
| Each company's history (last OK, durations, failures today, failure streak) | `company_runs` (one row per company per run) and `companies.last_success_at` |
| Hosts to leave alone after a 429/503 | `data/scrape/host_cooldowns.json` |
| Platform corrections | `overrides.yaml` (read by the API process once, at start-up) |

What *is* stored is each chunk once it starts: a `scrape_runs` row whose `scope` is
`auto fast: 25 companies, ~5 min` (or `auto slow: …`). The `auto <lane>:` prefix is how the
launcher knows which lane a running chunk belongs to.
