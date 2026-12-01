# `frontend/src/pages/Analytics.tsx`

**Source:** [Analytics.tsx](../../../../../frontend/src/pages/Analytics.tsx)
**In one sentence:** the job-market analytics page (`/analytics`): headline numbers and charts about the active jobs in a chosen country and posting-date range, all computed by the backend.

## What it does

The backend does the counting; this page draws the result with plain HTML/CSS bars (no chart
library). Filters at the top: posted-from / posted-to dates, presets (Last 7 days, 30 days, 90 days,
1 year, Any date), country (India by default, or All countries), "All companies" vs "Without top 5"
(drops the five companies with the most jobs, so one giant employer does not dominate), and a Refresh
button. Filters are mirrored into the URL (`from`, `to`, `country`, `exclude_top`) so a view can be
shared. Hovering any bar or cell shows a tooltip with the exact count and share.

Data is always fresh: the query is never considered cached (`staleTime: 0`), refetches on every visit
and when the window regains focus, and keeps the old numbers dimmed while new ones load.

## Where it fits

- Route `/analytics` in [App.tsx](../App.md).
- Backend: `GET /analytics` in [api/analytics.md](../../../backend/jobhunt/api/analytics.md), which
  also defines the skill-category and seniority rules described in the section notes.
- Company names link to [Jobs](Jobs.md) filtered by company (and country, if one is set).

## API calls

| Call | Parameters |
|---|---|
| `GET /analytics` | `country` (`India` by default; empty string for all countries), `posted_from`, `posted_to` (YYYY-MM-DD, only if set), `exclude_top` (only if non-zero, the UI uses 5). |

## What the user sees

- **Header**: when computed and when the last scrape finished (`data_as_of`).
- **Four stat tiles**: active jobs in scope; companies with at least one job; share with a posting
  date; and either undated jobs (no date range) or "Left out: no date" (with a date range, undated jobs
  cannot be placed in it and are excluded, never estimated). With "Without top 5", the excluded
  company names are listed.
- **01 Company coverage**: one chip per company scrape status with a count; clicking lists the
  companies. Counts companies, so it ignores the filters.
- **02 Jobs by skill category**: horizontal bars (rules check the title, then the department).
- **03 Company concentration**: top companies by job count with a running cumulative share, plus
  "N more jobs at M other companies".
- **04 Seniority**: level bars (Junior / Mid / Senior / Unclear), "how each level was decided" (the
  evidence used), and a 100% stacked bar of level per skill category.
- **05 Posted date**: age buckets, "Most undated jobs" by company, postings by month (last 24 months as
  columns; older ones summed in a note), and a heatmap of age by category (each cell is its share of
  the row; darker = larger).

## Functions and classes

### Constants
- `BAR` (one blue for single-series bars), `LEVEL_COLOR` (ordered blue ramp for Junior/Mid/Senior,
  grey for Unclear), `HEAT` (8-step blue scale), `UNKNOWN` (names drawn grey because they mean
  missing data: "Unclear", "Not stated", "Other / unclear from title"), `PRESETS`.

### Helpers `iso(d)`, `daysAgo(n)`, `fmt(n)`, `pct(n, of)`
- Local date as YYYY-MM-DD; that date n days ago; number with thousands separators; percentage with
  one decimal or "—" when the total is 0.

### `useTip() -> {bind, node}`
- **What it does:** a tiny tooltip. `bind(text)` returns mouse handlers to spread on an element;
  `node` is the floating box to render once.

### `Section`, `Stat`, `Bars`, `Legend`, `Stacked`, `Heatmap`, `Months`
- Layout and chart building blocks. `Bars` scales to the largest value and can link labels and add
  an extra right column. `Stacked` draws proportional segments with 2px gaps. `Heatmap` picks a colour
  step from the row share (boosted ×1.6 so small shares are visible) and uses neutral colours for
  "Not stated". `Months` labels about 8 evenly spaced months.

### `Analytics()` (default export)
- **What it does:** keeps filters in React state initialised from the URL, writes changes back with
  `replace` (no new history entry), builds the query, renders filters and sections.
- **Notes:** the code comment says `useSearchParams`' value can be stale right after setting it, so
  the URL is only written, never read back, here.

## Gotchas and limits

- The coverage note says "Scrape status of all 500 companies", but the company list has grown (about
  740 companies now); the hard-coded number is out of date.
- Choosing "India" in the country dropdown clears the URL parameter, because India is the default.
- Date presets are computed in the browser's local date.
