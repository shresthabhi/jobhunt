# `frontend/src/pages/Companies.tsx`

**Source:** [Companies.tsx](../../../../../frontend/src/pages/Companies.tsx)
**In one sentence:** the operations page (`/companies`): every company with its platform, adapter and scrape status, buttons to start scrapes, the scheduler summary, and the recent runs with their errors.

## What it does

The top line totals active jobs and how many companies have any. A **scrape bar** says whether a
scrape is running (with run id, scope, start time and a link to [LiveScrape](LiveScrape.md)),
summarises the automatic scrape queue, and has "Scrape all now" (with a confirm dialog warning that a
full run takes a few hours) and, when an adapter is selected, "Re-run all <adapter>".

Below are **status chips** (one per company status such as OK, BLOCKED, FAILED, NEEDS_BROWSER,
NO_CAREERS_PAGE, EXTERNAL_BOARD_ONLY, with counts; click to filter), a text search over name and
sector, and an adapter dropdown. The **company table** shows name and sector, detected platform and
adapter tag ("no adapter" if none), status, active jobs (links to the Jobs page for that company),
last success time, the error or last note or correction, and a "Re-run" button. Clicking a name expands
a panel with careers page, API endpoint, platform claimed in the input CSV, correction, evidence, last
run note, last run time, and recent errors.

At the bottom, **Recent runs** lists the last 15 runs (any kind): id, start, trigger and scope,
status, OK/failed companies, jobs seen, new (links to those jobs), updated and closed. Clicking a run id
expands its error list.

When a running scrape finishes, the page notices and refreshes companies, runs, jobs, facets and the
header counts, then says "Scrape finished."

## Where it fits

- Route `/companies` in [App.tsx](../App.md).
- Backend: [api/admin.md](../../../backend/jobhunt/api/admin.md) (companies, runs, scrape, schedule);
  starting a scrape spawns a `jobhunt.scrape` process via [api/launcher.md](../../../backend/jobhunt/api/launcher.md);
  the schedule comes from [api/scheduler.md](../../../backend/jobhunt/api/scheduler.md) and
  [planner.md](../../../backend/jobhunt/planner.md).

## API calls

| Call | When | Purpose |
|---|---|---|
| `GET /companies` | on load | All companies (filtering is done in the browser). |
| `GET /scrape` | every 3 s while running, else every 30 s | Is a scrape running? (key `['scrape-status']`, shared with the header). |
| `POST /scrape` with `{}` / `{companies:[name]}` / `{adapters:[tag]}` | buttons | Start a full, single-company, or per-adapter scrape. Returns 202 and a `ScrapeStatus`; errors (409 already running, 422 unknown company/adapter) appear as the message line. |
| `GET /schedule` | on load | Scrape queue summary for the scrape bar. |
| `GET /companies/{id}` | panel opened | Company detail with `recent_errors`. |
| `GET /runs?limit=15` | on load | Recent runs table. |
| `GET /runs/{id}` | run expanded | That run's errors. |

## Functions and classes

### `STATUS_STYLE` (constant)
- Colours per company status: OK green, NEEDS_BROWSER amber, BLOCKED/FAILED red, NO_CAREERS_PAGE and
  EXTERNAL_BOARD_ONLY grey; anything else grey.

### `Companies()` (default export)
- **What it does:** loads data, owns the search/status/adapter filters and which row is open, and
  starts scrapes through a TanStack `useMutation`.
- **Side effects:** `POST /scrape` starts a backend process; on success the returned status is put
  straight into the `['scrape-status']` cache. On the running→not-running change it invalidates the
  `companies`, `runs`, `jobs`, `facets` and `health` queries.
- **Notes:** "Re-run" is disabled when the company has no adapter, a scrape is running, or a start is
  pending.

### `ScrapeBar({status, message, busy, onRunAll, onRunAdapter, adapter})`
- **What it does:** the status line and buttons. When the scheduler is enabled it shows e.g.
  "Scrape queue 09:00–18:00 America/New_York · 120 companies left today (~95 min; 100 fast, 20 slow,
  run side by side) · held back: <count> <reason>, … · next <time>" (the held-back part lists the
  `skipped` counts from `GET /schedule`, and is omitted when empty). Otherwise: "Scheduled
  scraping is off (JOBHUNT_SCHEDULER_ENABLED)".
- **Side effects:** fetches `GET /schedule` (cached; not polled).

### `CompanyPanel({id})`
- **What it does:** the expanded detail for one company (fields listed above), links open in a new tab.

### `Runs()`
- **What it does:** the recent-runs table. "New" links to `/?run_id=<id>&include_closed=true`.

### `RunErrors({id})`
- **What it does:** scrollable list of the run's errors: company (or "run"), message, URL.

## Gotchas and limits

- The company list is fetched once and filtered client-side; it is refreshed only after a scrape
  finishes (or when the cache goes stale and the page remounts).
- The console has no buttons for resuming or cancelling runs (`POST /runs/{id}/resume|cancel` exist
  on the backend); interrupted runs are resumed automatically by the backend when `JOBHUNT_AUTO_RESUME`
  is on, or with `make resume RUN=<id>`.
