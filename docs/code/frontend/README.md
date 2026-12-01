# `frontend/` — the admin / ops console

**Source:** [frontend/](../../../frontend/)
**In one sentence:** a small React web app for operating the scraping backend: browse the stored
jobs, see which companies scrape cleanly, start scrapes, watch a scrape live, and read analytics.

## What it is (and is not)

jobhunt is a job-**scraping backend**. It finds which ATS (applicant tracking system: the software a
company uses to post jobs, such as Greenhouse or Workday) each company uses, fetches the postings,
and stores them. This console is the operator's window into that backend. It is not the end-user
product: user onboarding and resume matching live in a separate service that reads jobs from
`GET /feed/jobs`. The console has no login, no personal job tracking and no saved searches (those
pages were removed). The only "personal" state it keeps is a "new since your last visit" timestamp
in the browser's own storage ([lastVisit.ts](src/lib/lastVisit.md)).

Tech: React 19, React Router 7 (page URLs), TanStack Query 5 (fetching and caching API data),
Tailwind CSS 4 (utility classes for styling), DOMPurify (cleans scraped HTML before showing it),
built and served by Vite 8. See [package.json](package.md).

## How it talks to the API

Every request goes to a path that starts with `/api`, on the same address the page was loaded from.
In development, Vite's dev server forwards (proxies) those requests to the FastAPI backend and strips
the `/api` prefix, so `/api/jobs?page=1` becomes `http://localhost:8427/jobs?page=1`. The target is
`VITE_BACKEND_URL` if set, otherwise `http://localhost:$UVICORN_PORT` (port read from the shell, then
from the repo-root `.env`, default 8427). Because the browser only ever talks to its own origin, no
CORS (cross-origin browser permission) setup is needed. Details: [vite.config.ts](vite.config.md).

All JSON calls go through one helper, `api()` in [lib/api.ts](src/lib/api.md). Plain links
(CSV export, stored job files) also point at `/api/...` and go through the same proxy.

There is no production build served by the backend. `npm run build` only type-checks and bundles
(used by `make test`); the Docker image also runs the dev server.

## How to run it

| What | Command | Notes |
|---|---|---|
| Backend + console together | `make dev` (repo root) | runs `make backend` and `make frontend` in parallel |
| Console only | `make frontend` or `cd frontend && npm run dev` | http://localhost:5180 (override with `FRONTEND_PORT`) |
| Type-check + build | `cd frontend && npm run build` | also part of `make test` |
| Lint | `cd frontend && npm run lint` | oxlint |
| Docker | `docker compose up --build` | frontend container proxies to `http://backend:8000` |

The backend must be running, or the header shows "backend unreachable".

## Pages and the API endpoints they call

Routes are defined in [App.tsx](src/App.md). The header on every page calls `GET /health` (job and
company counts) and `GET /scrape` every 15 s (shows a pulsing dot next to "Live scrape" while a
scrape runs).

| Route | Page | API calls | What the user sees |
|---|---|---|---|
| `/` | [Jobs](src/pages/Jobs.md) | `GET /jobs?…&page&page_size=25`, `GET /jobs/facets`, `GET /jobs?page_size=1&seen_after=…`; link to `GET /export?…` | Search box, filter sidebar, sortable paged job list, "new since last visit" banner, CSV export |
| `/jobs/:id` | [JobDetail](src/pages/JobDetail.md) | `GET /jobs/{id}`; links to `GET /jobs/{id}/files/{name}` | One job: all normalised fields ("not stated" when missing), sanitised description, stored files |
| `/analytics` | [Analytics](src/pages/Analytics.md) | `GET /analytics?country&posted_from&posted_to&exclude_top` | Charts of the job market: coverage, skill categories, company concentration, seniority, posting age |
| `/companies` | [Companies](src/pages/Companies.md) | `GET /companies`, `GET /companies/{id}`, `GET /scrape` (polled), `POST /scrape`, `GET /schedule`, `GET /runs?limit=15`, `GET /runs/{id}` | Company table with status and adapter, re-run buttons, scrape bar with schedule summary, recent runs and their errors |
| `/scrape` | [LiveScrape](src/pages/LiveScrape.md) | `GET /scrape/live[?run_id]` (polled every 2 s while running), `GET /runs?limit=20&kind=scrape` | Progress of the current or a chosen run: per-outcome bar, job counts, process info, in-flight companies, finished companies |
| `/scrape-health` | [ScrapeHealth](src/pages/ScrapeHealth.md) | `GET /analytics/scrape?days&window=7[&full_runs_only=true]`, `GET /scrape` (every 15 s) | Day-by-day scrape reliability: transitions chart, durations, per-company verdicts |
| anything else | `NotFound` in App.tsx | none | "Page not found." |

The backend also offers `POST /runs/{id}/resume`, `POST /runs/{id}/cancel` and `GET /feed/jobs`;
the console does not call them.

## Files

| File | Summary |
|---|---|
| [package.json](package.md) | Dependencies and the `dev` / `build` / `lint` / `preview` scripts. |
| [vite.config.ts](vite.config.md) | Dev server on port 5180 and the `/api` proxy to the backend. |
| [src/main.tsx](src/main.md) | Entry point: mounts the app with the query cache and router. |
| [src/App.tsx](src/App.md) | Header navigation, backend status, and the route table. |
| [src/index.css](src/index.md) | Loads Tailwind and styles for scraped job-description HTML. |
| [src/components/ui.tsx](src/components/ui.md) | Shared small pieces: badges, loading/error boxes, search snippets, date formatting, pager, labelled field. |
| [src/lib/api.ts](src/lib/api.md) | The `api()` / `send()` fetch helpers and TypeScript types for every API response. |
| [src/lib/filters.ts](src/lib/filters.md) | Converts the Jobs page filters to and from the URL query string. |
| [src/lib/lastVisit.ts](src/lib/lastVisit.md) | "New since last visit" baseline in browser storage; UTC date parsing. |
| [src/pages/Jobs.tsx](src/pages/Jobs.md) | Job search page with filters, sort, paging and CSV export. |
| [src/pages/JobDetail.tsx](src/pages/JobDetail.md) | One job's full record and stored files. |
| [src/pages/Analytics.tsx](src/pages/Analytics.md) | Job-market charts computed by the backend. |
| [src/pages/Companies.tsx](src/pages/Companies.md) | Company list, scrape controls, recent runs. |
| [src/pages/LiveScrape.tsx](src/pages/LiveScrape.md) | Live progress of a scrape run. |
| [src/pages/ScrapeHealth.tsx](src/pages/ScrapeHealth.md) | Scrape reliability over recent days. |

Not documented separately: `index.html`, `tsconfig*.json`, `.oxlintrc.json`, `Dockerfile`
(`node:22-slim`, `npm ci`, runs `npm run dev`) and `public/` icons.
