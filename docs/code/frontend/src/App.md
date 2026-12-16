# `frontend/src/App.tsx`

**Source:** [App.tsx](../../../../frontend/src/App.tsx)
**In one sentence:** the page shell: a sticky header with navigation and a backend status line, plus the table mapping URLs to pages.

## What it does

Every screen of the console shares this header. It shows the "jobhunt" name, links to the six
main pages, and on the right a one-line status from the backend ("12,345 active jobs · 738
companies", or "backend unreachable" in red if the API cannot be reached). While a scrape is running,
a small pulsing blue dot appears next to "Live scrape".

Below the header, React Router picks the page component from the URL.

## Where it fits

- Rendered by [main.tsx](main.md).
- Uses `api()` and the `Health` / `ScrapeStatus` types from [lib/api.ts](lib/api.md).
- Calls `GET /health` (defined in `backend/jobhunt/main.py`, see [main.md](../../backend/jobhunt/main.md))
  and `GET /scrape` ([admin.md](../../backend/jobhunt/api/admin.md)).

## Functions and classes

### `nav` (constant)
- **What it does:** the header links, in order: Jobs `/`, Analytics `/analytics`, Companies
  `/companies`, Live scrape `/scrape`, Scrape health `/scrape-health`, Resumes `/resumes`. Only the
  Jobs link uses `end` (exact match), so it is not highlighted on `/jobs/12`. The other links are
  highlighted on any path below them: Resumes stays highlighted on `/resumes/3` and on a match run
  page `/resumes/3/matches/7`.

### `BackendStatus()`
- **What it does:** fetches `GET /health` (query key `['health']`) and shows "checking backend…",
  "backend unreachable", or active-job and company counts.
- **Side effects:** one network request (cached 30 s by the default `staleTime`). Other pages
  invalidate `['health']` after a scrape finishes ([Companies](pages/Companies.md)).

### `LiveDot()`
- **What it does:** polls `GET /scrape` every 15 s (query key `['scrape-status']`) and renders a
  pulsing dot if `running` is true, otherwise nothing.
- **Notes:** the same query key is used by Companies and ScrapeHealth, so they share one cached answer.

### `NotFound()`
- **What it does:** shown for any unknown path: "Page not found."

### `App()` (default export)
- **What it does:** renders the header and the routes:

| Path | Page |
|---|---|
| `/` | [Jobs](pages/Jobs.md) |
| `/jobs/:id` | [JobDetail](pages/JobDetail.md) |
| `/analytics` | [Analytics](pages/Analytics.md) |
| `/companies` | [Companies](pages/Companies.md) |
| `/scrape` | [LiveScrape](pages/LiveScrape.md) |
| `/scrape-health` | [ScrapeHealth](pages/ScrapeHealth.md) |
| `/resumes`, `/resumes/:id` | [Resumes](pages/Resumes.md) |
| `/resumes/:id/matches/:runId` | [MatchRun](pages/MatchRun.md) (one match run of resume `:id`) |
| `*` | `NotFound` |

## Data in and out

- `GET /api/health` → `{status, companies, jobs, active_jobs}`.
- `GET /api/scrape` → `ScrapeStatus` (only `running` is used here).
