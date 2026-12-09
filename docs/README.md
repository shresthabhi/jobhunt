# jobhunt technical documentation

jobhunt is a **job-scraping backend**: it finds out which job platform each of ~740 companies
uses, fetches every posting from the source, keeps a clean, de-duplicated copy in a database
(plus the raw source files on disk), and serves it over an HTTP API. A separate service
(onboarding, résumé matching, suggestions) will consume the jobs through
[`GET /feed/jobs`](integration.md).

## Start here

| Document | Read it to learn… |
|---|---|
| [System design](system-design.md) | The architecture, processes, life of a scrape run, scheduling, how stopping/resuming works, how to extend it and how it scales |
| [Database design](database-design.md) | Every table and column, how a job row changes over time, indexes, transactions, migrations, moving to Postgres |
| [Integration](integration.md) | The change-feed contract for the matching service, with a reference sync loop |
| [Code reference](code/) | One page per source file, mirroring the repository layout, explaining every function in plain terms |
| [Design documents](designs/) | Proposed changes, written before they are built (for example, getting the scraper ready for the Hetzner server) |
| [Brainstorms](brainstorms/) | Idea exploration that came before the designs, with follow-up session lists |

## Code reference map

The `code/` folder mirrors the repository. Each folder has a `README.md` with a table of its files.

```
code/
├── root-files.md                     Makefile, config.yaml, .env, Docker, launch config
├── backend/
│   ├── jobhunt/                      the Python package (overview: README.md)
│   │   ├── *.md                      core: settings, db, models, scrape, checkpoint, storage,
│   │   │                             planner, live, reports, classify, seed, manual_import, …
│   │   ├── adapters/                 one page per job platform + the adapter pattern
│   │   ├── api/                      HTTP endpoints, launcher, scheduler, change feed
│   │   ├── crawl/                    polite HTTP client, cool-downs, live progress hooks
│   │   ├── discovery/                careers-page probing and platform detection
│   │   └── tools/                    one-off maintenance scripts
│   ├── alembic/README.md             database migrations
│   └── tests/README.md               how tests work, what each covers
└── frontend/                         the admin console (React)
```

Entry points:

* [code/backend/jobhunt/README.md](code/backend/jobhunt/README.md) — package overview and "life of a scrape run"
* [code/backend/jobhunt/adapters/README.md](code/backend/jobhunt/adapters/README.md) — how adapters work, all platforms
* [code/backend/jobhunt/api/README.md](code/backend/jobhunt/api/README.md) — every endpoint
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
