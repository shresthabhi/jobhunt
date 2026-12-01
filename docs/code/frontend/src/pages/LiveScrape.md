# `frontend/src/pages/LiveScrape.tsx`

**Source:** [LiveScrape.tsx](../../../../../frontend/src/pages/LiveScrape.tsx)
**In one sentence:** the live view of a scrape run (`/scrape`): overall progress, job counts, the process's health, companies being scraped right now, and companies already finished.

## What it does

A scrape run visits hundreds of companies, several at a time, and can take hours. This page shows
where it is. By default it shows the current or most recent scrape run; a dropdown picks any of the
last 20 scrape runs. While the run is active the page refreshes every 2 seconds and the clocks tick
every second.

The backend gets this data from a live "snapshot" file the scrape process rewrites as it works
(`source: 'live'`). For runs that started before live tracking existed it rebuilds what it can from
the scrape log (`source: 'log'`); the page then shows a yellow note explaining that in-progress
companies and the updated/unchanged split are not available. If neither exists, it shows only the
run's stored totals.

## Where it fits

- Route `/scrape` in [App.tsx](../App.md); linked from [Companies](Companies.md).
- Backend: `GET /scrape/live` and `GET /runs` in [api/admin.md](../../../backend/jobhunt/api/admin.md);
  snapshot and log parsing in [live.md](../../../backend/jobhunt/live.md); per-request progress hooks in
  [crawl/progress.md](../../../backend/jobhunt/crawl/progress.md).

## API calls

| Call | When | Purpose |
|---|---|---|
| `GET /scrape/live` or `GET /scrape/live?run_id=N` | on load; every 2 s while `running` | `LiveResponse`: the run row, live/log state, whether it is running. |
| `GET /runs?limit=20&kind=scrape` | on load | Choices for the run dropdown. Uses query key `['runs']`, the same key as the Companies page's `/runs?limit=15` call, so whichever loaded first can be shown by the other until refetched. |

## What the user sees

1. **Header**: "Scrape run #N", a state pill (Running / Finished / Failed / stopped / "Stopped
   unexpectedly" when the snapshot is stale but the run row still says running / other status),
   trigger, scope, start time, and "running for" or "took" a duration.
2. **Progress**: "X of Y companies finished · Z in progress · W waiting to start", a percentage, a bar
   split by outcome (Done green, Failed red, Blocked amber, Skipped-no-adapter grey, in progress blue),
   and six count tiles.
3. **Jobs from finished companies** (OK companies only): jobs seen, new, already stored, changed
   (live only), closed; link "See the N new jobs →" to `/?run_id=N&include_closed=true`.
4. **Process** (live only): stage (Starting up / Scraping companies / Saving run results / Finished /
   Stopped with an error, plus detail), command line, process ID, concurrency, last heartbeat (red
   "the scrape process has stopped responding" when stale), started by.
5. **In progress now** (live and running only): per company, the adapter, current stage, activity note
   (e.g. an HTTP 429 back-off), elapsed time, request count (+ cache hits), last URL (shortened), last
   HTTP status and how long ago. Footnote: about one request per second per site (3 s for Workday).
6. **Finished companies**: filter buttons (All / Done / Failed / Blocked / Skipped with counts), a
   company search, and a table (most recent first) with result, error, closing-skipped reason, jobs,
   new, old, changed, closed, time taken, finish time. Count columns are blank for non-OK rows.

## Functions and classes

### `STATUS` (constant)
- Label and colours for OK ("Done"), FAILED, BLOCKED, NO_ADAPTER ("Skipped (no adapter)").
  Unknown statuses fall back to the FAILED style in the finished table.

### `useNow(active) -> number`
- **What it does:** current time in ms, re-rendered every second while `active`.

### `dur(seconds)`, `since(iso, now)`, `shortUrl(u)`
- Helpers: "1h 5m" / "3m 07s" / "12s"; seconds since a UTC timestamp; `host + path` with long paths cut
  to 45 characters plus "…".

### `LiveScrape()` (default export)
- **What it does:** holds the chosen run id, runs both queries, renders `RunHeader` and either `Body`
  or `RunTotalsOnly`. Shows "No scrape has run yet." when there is no run.

### `RunHeader({data, now, runs, runId, setRunId})`, `Body({data, now})`, `Tile(...)`,
### `ProcessPanel(...)`, `RunningTable(...)`, `FinishedTable({rows})`, `RunTotalsOnly({run})`
- The sections described above. `Body` computes totals: `total` is the snapshot's `total` or
  done + running; job sums use only OK rows.

## Gotchas and limits

- If `total` is 0 the bar widths divide by zero (NaN%); the browser ignores the invalid width, so
  nothing is drawn.
- "Changed" and "Waiting to start" show "—" for log-rebuilt runs.
- Polling stops when `running` becomes false; selecting an old run never polls.
