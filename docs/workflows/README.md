# Workflows: how scraping and matching work, end to end

These pages follow the data through the whole system, one workflow at a time. Each workflow is
drawn three times, so you can read it at the level you need:

| View | Question it answers | Look for |
|---|---|---|
| **A. Plain language** | What happens, and why? | Boxes are steps a person would recognise |
| **B. Code map** | Which file calls which file? Where do the frontend and the backend meet? | File names, HTTP calls (`GET /…`), process starts |
| **C. Data and storage** | What is produced, who hands it to whom, and where is it kept? | Tables (cylinders), files (folders), what moves along each arrow |

| # | Page | Covers |
|---|---|---|
| 1 | [Adding companies](1-adding-companies.md) | The input CSV and what each column means, seeding, discovery, triage (overrides and per-company configs), and how a company ends up in the scheduler's queue |
| 2 | [A scheduled scrape](2-scheduled-scrape.md) | The one-minute tick, what it checks, how a chunk is planned and started, what a scrape writes, and what the console shows |
| 3 | [Worked examples](3-worked-examples.md) | Razorpay (Greenhouse API), Target (Workday), Cognizant (browser) and Tata 1mg (blocked), followed through workflows 1 and 2 with their real numbers |
| 4 | [Job matching](4-job-matching.md) | Resume upload, Extract, starting a match, the match process, "new today", and the CSV download |
| 5 | [Edge cases to remember](5-edge-cases.md) | Behaviour that is easy to forget and has bitten before |
| 6 | [Three ways to scrape](6-scrape-methods.md) | Easy (Greenhouse), complicated (Workday) and different (web pages), with three real companies each and the exact database rows and files every one touched |
| 7 | [The scrape planner](7-scrape-planner.md) | How the next companies are chosen (skips, order, lanes, chunks), a real day explained, and what to check when nothing is running |

## Reading the diagrams

The diagrams are [Mermaid](https://mermaid.js.org/), which GitHub and VS Code show as pictures.
In views B and C:

- A **cylinder** is a database table in `data/jobhunt.db` (SQLite), unless it says otherwise.
- A **folder shape** (`/…/`) is a file or folder on disk, relative to the repo root.
- A **double box** is a separate operating-system process.
- `GET /x` on an arrow is an HTTP request from the browser to the API. In the browser the path
  starts with `/api`; the Vite dev server removes that prefix and forwards the request to the
  backend ([vite.config.md](../code/frontend/vite.config.md)).

## Where the details live

These pages explain the flow. They do not repeat every function: each file has its own page
under [docs/code/](../code/backend/jobhunt/README.md), and each step links to it. Other pages
that go deeper:

- [system-design.md](../system-design.md): processes, recovery and scaling
- [database-design.md](../database-design.md): every table and column
- [scoring-flow.md](../scoring-flow.md): how one job is scored against a resume, with the numbers
- [cache-and-storage.md](../cache-and-storage.md): the HTTP cache and the job folders

Facts and numbers were checked against the code and the database on 2026-12-22 (pages 1, 3 and 4),
2026-12-25 (pages 2, 5 and 6) and 2026-12-27 (page 7).
