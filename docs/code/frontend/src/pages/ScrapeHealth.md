# `frontend/src/pages/ScrapeHealth.tsx`

**Source:** [ScrapeHealth.tsx](../../../../../frontend/src/pages/ScrapeHealth.tsx)
**In one sentence:** the scrape-reliability page (`/scrape-health`): day by day, how many companies were scraped, which ones broke or recovered, how long each took, and a per-company verdict for the last 7 days.

## What it does

Scrapers break silently when a company changes its careers site. This page compares each company's
result with its previous attempted day to surface those changes. Days are counted in the schedule
timezone (from `config.yaml`), by the day each run started; a company attempted twice in one day
counts once, with its last result.

Controls: "All runs" vs "Full runs only" (the backend keeps runs over all companies plus scheduled
chunks/batches, which are slices of the daily scrape, and drops ad-hoc single-company or per-adapter
re-runs; useful for like-for-like comparisons, since reruns within an hour hit the HTTP cache and look fast) and a 7 / 14 / 30-day range
(14 by default). Both live in the URL (`full=1`, `days=7|30`).

## Where it fits

- Route `/scrape-health` in [App.tsx](../App.md).
- Backend: `GET /analytics/scrape` in [api/scrape_health.md](../../../backend/jobhunt/api/scrape_health.md),
  computed from the `company_runs` table (one row per company per run, filled by
  [run_history.md](../../../backend/jobhunt/run_history.md)).

## API calls

| Call | When | Purpose |
|---|---|---|
| `GET /analytics/scrape?days=N&window=7[&full_runs_only=true]` | on load and when controls change | All data on the page. `window=7` is fixed: verdicts always cover the last 7 days. |
| `GET /scrape` | every 15 s | Shows a blue note while a scrape runs ("its companies are added here when it finishes"). |

## What the user sees

1. **Headline tiles** for the latest day with runs, compared with the previous one: companies tried
   (with ▲/▼ change), success rate (OK, failed, blocked), regressed, recovered, new companies (and in
   the last 7 days), and median / p95 time per OK company.
2. **"What happened to each company, day by day"**: a stacked column per day, split into Stayed OK,
   Recovered, New · OK, New · failed, Regressed, Still failing; hover for counts and meaning. A
   "Table view" expands to the same numbers plus runs, tried, OK, failed, success %, new companies and
   new jobs; regressed counts are bold red.
3. **"Time to scrape one company"**: per day, OK and failed rows with n, mean, p50/p80/p90/p95/p99,
   max, and a log-scale strip (dot at p50, ticks at p80–p99, line to max). Percentiles are
   nearest-rank (each is a real observed time). Untimed attempts (rebuilt from logs) are counted
   separately.
4. **"Company verdicts · last 7 days"**: tabs Needs attention (regressed, flaky, or an OK run with a
   jobs drop or slow flag), Regressed, Flaky, Recovered, New, Still failing, Healthy, All, and "Not
   tried this week" (companies with an adapter but no attempt in the window). A filter box matches
   company or adapter. The table shows company, adapter and "added <date>", verdict (and status before
   the window), a 7-square history strip (green OK, orange blocked, red failed, dashed not attempted),
   current streak, latest/median jobs (⚠ drop when under half the median), latest/median time (⚠ slow
   when over twice the median), and the latest error.

## Functions and classes

### Constants
- `C` colours (OK green, blocked orange, failed red, recovered blue, new-OK light blue, neutral grey,
  grid). `T_META` labels/colours/help text per transition; `V_META` labels/help/text colour per
  verdict; `PCTS` the percentile columns.

### Helpers `fmt`, `pctOf`, `dur`, `dayLabel`, `weekday`
- Number formatting; whole-number percentage; durations ("4.2s", "37s", "3m 05s", "1h 07m", "—" for
  null); date labels built from YYYY-MM-DD in local time (no timezone shift).

### `useTip()`, `Section`, `Delta`, `Stat`, `Legend`, `Toggle`
- Tooltip (multi-line, kept on screen), card section, "▲ n vs previous day" (green/red when a
  direction is good/bad, grey when neutral), stat tile, colour legend, segmented button group.

### `TransitionColumns({days, tip})`, `DailyTable({days})`
- The day-by-day chart (column height proportional to companies tried) and its table (newest day
  first, days with no attempts hidden).

### `PctStrip(...)`, `DurationTable({days, tip})`
- The log-scale duration strips and table. The scale runs from the smallest p50 (at least 0.1 s) to
  the largest max (at least 10× the low end), with grid lines at 1s, 10s, 1m, 10m, 1h, 10h when in range.

### `StatusSquare(...)`, `CompanyTable({rows, winDays, tip})`, `NotTried({rows, needle})`
- History squares, the verdict table, and the not-tried list ("Every company with an adapter was tried
  this week." when empty).

### `ScrapeHealth()` (default export)
- **What it does:** reads `days` and `full` from the URL, fetches, computes the latest/previous active
  day, the attention list and tab counts, and renders the sections.
- **Side effects:** URL updates use `replace` (no new history entries).

## Gotchas and limits

- The company filter lowercases the typed text but compares it to the adapter name as-is, so it relies
  on adapter tags being lowercase (they are today).
- Tab and verdict state are not in the URL; reloading returns to "Needs attention".
