# `frontend/src/pages/Jobs.tsx`

**Source:** [Jobs.tsx](../../../../../frontend/src/pages/Jobs.tsx)
**In one sentence:** the home page (`/`): full-text search and filters over every stored job, with sorting, paging, "new since last visit" markers and CSV export.

## What it does

It lets an operator check what the scrapers have collected. A search box (searches titles and
descriptions, supports `"exact phrase"`, `-exclude`, `OR`) sits above a paged list of 25 jobs. A
sidebar holds filters built from facet counts (how many jobs have each country, city, workplace type
and so on). Every filter lives in the URL, so a view can be bookmarked or shared and the Back button
works.

Each row shows title (link to [JobDetail](JobDetail.md)), "closed" if inactive, company, location,
workplace type (a teal "Remote" badge for remote jobs; hybrid and onsite as plain capitalised text),
stated experience, stated salary, a highlighted search snippet, posted date (or
"Posting date not stated"), how long ago the job was first seen, the closing date if any, and an
"Apply ↗" link to the company site. Jobs first seen since the viewer's last visit get a blue "new"
badge.

## Where it fits

- Route `/` in [App.tsx](../App.md). Linked from [Companies](Companies.md) (`/?company=…`,
  `/?run_id=…&include_closed=true`), [LiveScrape](LiveScrape.md), [Analytics](Analytics.md) and
  [JobDetail](JobDetail.md).
- Uses [filters.ts](../lib/filters.md) (URL ↔ filters), [lastVisit.ts](../lib/lastVisit.md)
  ("new" baseline), [ui.tsx](../components/ui.md) (Snippet, Pager, RemoteBadge, dates).
- Backend: `GET /jobs`, `GET /jobs/facets`, `GET /export` in
  [api/jobs.md](../../../backend/jobhunt/api/jobs.md); filter semantics in
  [api/query.md](../../../backend/jobhunt/api/query.md).

## API calls

| Call | When | Purpose |
|---|---|---|
| `GET /jobs?<filters>&page=N&page_size=25` | whenever the URL changes | The visible page. Previous results stay on screen while the next load ("· updating…"). |
| `GET /jobs/facets` | once (cached) | Values + counts for the filter checkboxes and suggestion lists. Called without `include_closed`, so counts cover active jobs only. |
| `GET /jobs?page_size=1&seen_after=<baseline>` | when a baseline exists | Only `total` is used: the count of new jobs for the banner. |
| `GET /export?<filters>` | plain link ("Export CSV") | Downloads the current search as CSV. Paging is not included. |

## Functions and classes

### `Jobs()` (default export)
- **What it does:** reads filters and `page` from the URL, runs the three queries, and lays out the
  sidebar, search box, banner, toolbar, list and pager.
- **Side effects:** network requests; the first render calls `visitBaseline()`, which updates browser
  storage; pager clicks scroll to top.
- **Notes:**
  - `setFilters(next, keepPage)` replaces all filters (used by "Clear all filters" and sort).
  - `patch(key, value)` changes one filter. It re-reads `window.location.search` rather than the
    render's copy, so a delayed update (the debounced search box) cannot undo a filter clicked in the
    meantime. Empty values remove the key. Any filter change drops `page`, returning to page 1.
  - New-jobs banner: "N new jobs since your last visit (time)" with "Show only new" (toggles
    `seen_after=<baseline>`) and "Mark all seen" (moves the baseline to now). On a first visit it
    shows a short note instead.
  - On small screens the sidebar is hidden behind a "Filters (n)" button.

### `JobRow({job, isNew})`
- **What it does:** one list row as described above. Location is `location_raw`, else
  city/state/country joined; omitted if none. Workplace is `RemoteBadge` when `workplace_type` is
  `remote`, otherwise the stored value as plain text (omitted if none).

### `SearchBox({value, onChange})`
- **What it does:** text input that waits 350 ms after typing stops, then writes the trimmed text to
  `q`. If the URL changes from elsewhere (Clear, Back), the box resyncs.

### `SORTS`, `SortSelect({filters, onChange})`
- **What it does:** sort dropdown: Best match / newest (default, no `sort` param), Posted date, First
  seen, Closing date, Company, Title. When a sort is chosen, an arrow button toggles `order`
  between `desc` (default) and `asc`.

### `FilterPanel({filters, facets, patch})`
- **What it does:** the sidebar, top to bottom:
  - **Match my profile** (`profile=true`): applies the `filters` section of `config.yaml` on the
    backend (title keywords, excluded words, locations, experience range).
  - **Country**: checkboxes, top 6 shown, includes "Not stated" (sent as `country=unknown`).
  - **City**: free-text tags with suggestions from facets.
  - **Workplace**: checkboxes (remote / hybrid / onsite as stored).
  - **Posted**: any time (including jobs with no date) or last 1/3/7/14/30/60 days.
  - **My experience (years)**: number; jobs that do not state experience are kept.
  - **Company**: tags, only exact facet names accepted (`strict`).
  - **Exclude title words**: free-text tags (`exclude`).
  - **Type**: employment type checkboxes.
  - **Source platform**: checkboxes, top 20, collapsed by default.
  - **More**: "Salary stated" (`has_salary=true`), "Include closed jobs" (`include_closed=true`).

### `Section({title, children, collapsed})`
- **What it does:** a collapsible `<details>` block with a small heading.

### `Checks({k, facet, selected, patch, limit = 8, unknown})`
- **What it does:** checkbox list from facet values with counts. Shows the first `limit` values plus
  any selected ones, with "Show N more". `null` facet values are hidden unless `unknown` is set, in
  which case they appear as italic "Not stated" with value `unknown`.

### `Tags({k, values, patch, suggestions, placeholder, strict})`
- **What it does:** chips with × to remove, plus an input with a browser `<datalist>` of suggestions.
  Enter or leaving the field adds the text; a case-insensitive match to a suggestion is replaced by
  the suggestion's exact spelling. With `strict`, text not matching a suggestion is ignored silently.

## Data in and out

- Reads/writes the URL query string; reads/writes `localStorage` / `sessionStorage` via lastVisit.
- No writes to the backend.

## Gotchas and limits

- Facets are fetched once and cached (30 s stale time), and do not narrow as other filters are applied.
- `page_size` is fixed at 25 here; the API allows up to 200.
- "Match my profile" depends on a server-side `config.yaml`, a leftover from the tool's personal
  origins; the backend still supports it.
