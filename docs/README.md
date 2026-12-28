# jobhunt technical documentation

jobhunt is a **job-scraping backend**: it finds out which job platform each of ~740 companies
uses, fetches every posting from the source, keeps a clean, de-duplicated copy in a database
(plus the raw source files on disk), and serves it over an HTTP API. It also stores uploaded
resumes and scores every active job against one resume on request (job matching, no LLM call).
A separate service (onboarding, suggestions) will consume the jobs through
[`GET /feed/jobs`](integration.md).

## Start here

| Document | Read it to learn… |
|---|---|
| [Workflows](workflows/README.md) | **Start here if you are new.** Adding companies, a scheduled scrape, four worked company examples, three scraping methods with three companies each, and job matching from upload to the daily list, each drawn three ways (plain language, which file calls which, where data is stored), plus edge cases to remember |
| [System design](system-design.md) | The architecture, processes, life of a scrape run, job matching, scheduling, how stopping/resuming works, how to extend it and how it scales |
| [Database design](database-design.md) | Every table and column (jobs, runs, resumes, match runs and results), how a job row changes over time, indexes, transactions, migrations, moving to Postgres |
| [Job matching design](designs/job-matching.md) | The reviewed design of job matching: goals, the config file, runs and match days, the vector interfaces, alternatives considered |
| [Missing descriptions](improvement/missing-descriptions.md) | To revisit: companies whose jobs are saved without a description or a country, why, and what to try |
| [How a job is scored](scoring-flow.md) | The full scoring flow as one diagram, with the real numbers from `scoring.yaml`, where text is cut, tiers, the final score, and a worked example |
| [Page data map](page-data-map/README.md) | Every page of the admin console with numbered boxes showing which table, folder or settings file each part comes from |
| [Server setup](server-setup.md) | How the site went live on a server: every command and why, the Docker setup, Cloudflare login, updating, everyday commands, troubleshooting, and where we got stuck |
| [Cache and storage](cache-and-storage.md) | What `data/cache/http`, `data/cache/pages` and `data/jobs` hold, file formats, TTLs, job IDs per adapter, edge cases, disk use |
| [Integration](integration.md) | The change-feed contract for the matching service, with a reference sync loop |
| [Code reference](code/) | One page per source file, mirroring the repository layout, explaining every function in plain terms |

## Code reference map

The `code/` folder mirrors the repository. Each folder has a `README.md` with a table of its files.

```
code/
├── root-files.md                     Makefile, config.yaml, scoring.yaml, .env, Docker, launch config
├── backend/
│   ├── jobhunt/                      the Python package (overview: README.md)
│   │   ├── *.md                      core: settings, db, models, scrape, checkpoint, storage,
│   │   │                             planner, live, reports, classify, seed, manual_import, …
│   │   ├── adapters/                 one page per job platform + the adapter pattern
│   │   ├── api/                      HTTP endpoints, launcher, scheduler, change feed
│   │   ├── crawl/                    polite HTTP client, cool-downs, live progress hooks
│   │   ├── discovery/                careers-page probing and platform detection
│   │   ├── resume/                   reading a resume: schema, the LLM call, computed years
│   │   ├── matching/                 job matching: scoring config, text rules, vectors,
│   │   │                             scores, the match run and its child process
│   │   └── tools/                    one-off maintenance scripts
│   ├── alembic/README.md             database migrations
│   └── tests/README.md               how tests work, what each covers
└── frontend/                         the admin console (React)
```

Entry points:

* [code/backend/jobhunt/README.md](code/backend/jobhunt/README.md) — package overview and "life of a scrape run"
* [code/backend/jobhunt/adapters/README.md](code/backend/jobhunt/adapters/README.md) — how adapters work, all platforms
* [code/backend/jobhunt/api/README.md](code/backend/jobhunt/api/README.md) — every endpoint
* [code/backend/jobhunt/matching/README.md](code/backend/jobhunt/matching/README.md) — how a match run scores jobs, the vector interfaces
* [code/root-files.md](code/root-files.md) — every setting and `make` target

## Glossary

| Term | Meaning |
|---|---|
| ATS | Applicant tracking system: the software a company uses to publish jobs (Greenhouse, Workday, Lever…) |
| Board token | The company's id on its ATS (e.g. `razorpay` in `boards.greenhouse.io/razorpay`) |
| Adapter | Code that knows how to read one ATS and turn its postings into our `Job` shape |
| Discovery | The one-off step that visits a careers page and records which ATS it uses |
| Run | One execution of the scraper over a set of companies (`scrape_runs` row) |
| Checkpoint | The `company_runs` row written the moment a company finishes in a run; lets a stopped run resume |
| Lane | The scheduler's two parallel queues: `slow` (Workday, browser sites) and `fast` (the rest) |
| Chunk | A short batch of companies the scheduler starts in one lane (~10 min of estimated work) |
| Partial result | An adapter couldn't read the whole board (e.g. rate limited); closures are skipped |
| Feed / cursor | `GET /feed/jobs` and the opaque bookmark a consumer passes back to get only newer changes |
| Match run | One scoring of every active job against one resume (`match_runs` row), in a child process |
| Match day | The local date a match run was created; the latest `ok` run of a day is that day's result |
| Tier | A, B or C: the first tier whose minimum title, requirements and experience scores a job meets. A and B count as matched |
| New (match) | A job is new for a resume on the day of its first match (`match_first_seen`), and never again |
