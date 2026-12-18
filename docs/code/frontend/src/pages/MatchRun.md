# `frontend/src/pages/MatchRun.tsx`

**Source:** [MatchRun.tsx](../../../../../frontend/src/pages/MatchRun.tsx)
**In one sentence:** the page for one match run (`/resumes/:id/matches/:runId`): the run's progress and counts, the `scoring.yaml` it used, and a filterable, paged table of the jobs it matched.

## What it does

A match run scores every active job against one resume and puts each shortlisted job in tier A, B
or C. This page shows one run. While the run is queued or running it shows the current stage and
refreshes every 2 seconds. When the run is `ok` it shows the matched jobs, best first, with every
part of each job's score, so the operator can see why a job landed in its tier.

A second view, "New today", lists every job first matched (tier A or B) for this resume on the
run's match day, including jobs that an earlier run that day found and this run no longer has.

## Where it fits

- Route `/resumes/:id/matches/:runId` in [App.tsx](../App.md). Reached from the Matches card on
  [Resumes](Resumes.md): the "Find matching jobs" button opens the new run here, each run in the
  day list links here, and "see them" links here with `?view=new`.
- Uses [lib/matches.ts](../lib/matches.md) (API calls, `PAGE_SIZE`, `isActive`, `fmtDuration`) and
  [ui.tsx](../components/ui.md) (`Badge`, `Card`, `Stat`, `Pager`, `RemoteBadge`, dates).
- Exports `StatusBadge` and `ReasonBadge`, which [Resumes](Resumes.md) also uses.
- Backend: [api/matches.md](../../../backend/jobhunt/api/matches.md).

## API calls

| Call | When | Purpose |
|---|---|---|
| `GET /matches/{run_id}` | on load; every 2 s while the run is `queued` or `running` | The run (query key `['match-run', runId]`). The backend marks a run whose process has died as `failed` with error "interrupted", so polling always ends. |
| `GET /matches/{run_id}/results?tier=…[&new=run][&remote=true]&page&page_size=100` | when the run is `ok` and the view is "This run" | The run's matched jobs. |
| `GET /resumes/{id}/new?day=<match_day>[&remote=true]&page&page_size=100` | when the run is `ok` and the view is "New today" | Jobs first matched on the run's match day. |

When the loaded run is no longer queued or running (on load of a finished run, or when a watched
run finishes) the page invalidates `['match-days', resumeId]`, so the Resumes page's day list is
fresh when the user goes back.

## URL query

All filters, the view and the page live in the URL, so a view can be bookmarked or shared. Changes
replace the current history entry, so Back leaves the page instead of stepping through filter
changes.

| Key | Values | Meaning |
|---|---|---|
| `tier` | `A`, `B`, `C`; repeated (`?tier=A&tier=C`) | Tiers to show. Unknown values are ignored. When none are in the URL, A and B are shown (and sent to the API). |
| `new` | `run` | Only jobs that are new in this run. |
| `remote` | `true` | Only jobs whose `workplace_type` is `remote`. |
| `view` | `new` | The "New today" view. Absent means "This run". |
| `page` | number, default 1 | Page of 100 rows. |

## What the user sees

1. **Header**: a link back to the resume (its filename, or "resume N"), "Match run N", the match
   day, a reason badge, a status badge, and, while active, a pulsing dot with the current `stage`.
2. **Run card**: eight `Stat` boxes (Active jobs, Shortlisted, Tier A, Tier B, Tier C, New in
   run, New today, Duration), then the start time and the embedding model. The card's corner shows
   the config hash (first 8 characters; the full hash on hover), a "not the current config" badge
   when `scoring.yaml` on disk has changed since the run, and a Show/Hide config toggle that
   displays the raw `scoring.yaml` text stored with the run.
3. **Filter bar** (only when the run is `ok`): a "This run" / "New today" switch; tier A/B/C
   checkboxes and "New in run" (hidden in the "New today" view); "Remote only" (both views);
   the total number of jobs; and a **Download CSV** link (when there is at least one job) that
   downloads every job of the current view and filters, all pages, with apply link, tier, scores,
   company, location and remote flag ([api/matches.py](../../../backend/jobhunt/api/matches.md)). The "New today" view adds a one-line explanation under the bar.
4. **Results table** and a pager (100 rows per page). Failed runs show only the header and Run card.

### Table columns

| Column | Content |
|---|---|
| Tier | A (green), B (blue) or C (grey) badge. |
| Score | Overall score, 3 decimals. |
| Job | Title linking to `/jobs/:id` ([JobDetail](JobDetail.md)); `RemoteBadge`; a "new in run" tag (not in the "New today" view) and a "new today" tag (always in the "New today" view); company and location; "matched as" the resume title that matched best; in the "New today" view, "first matched by run N · time". |
| Title | Title score. Hover shows its parts: word overlap and embedding similarity. |
| Reqs | Requirements score. Hover shows its parts: keywords and embedding. |
| Exp | Experience score, the job's years band (`3–5 y`, `5+ y`) unless the source is unknown, and where the years came from: stated, from description, from title level, similar titles, or unknown. |
| Recency | Recency score and the job's age in days ("12d old", or "no date"). |
| Skills | Skills the resume has (green) followed by skills it is missing (red). |

Scores show `—` when a part is `null`.

## Functions and classes

### `StatusBadge({run})` (exported)
- **What it does:** a badge with the run's status: queued grey, running blue, ok green, failed red.
  A failed run with an error shows it after a dot (for example "failed · interrupted").

### `ReasonBadge({reason})` (exported)
- **What it does:** "config change" (violet) for `config_change`; any other reason (`manual`) as
  written, grey.

### `ResultRow({r, newView})`, `ResultsTable({items, newView})`, `ScoreCell({value, title})`
- **What it does:** the table and rows described above. An empty result shows "No jobs match these
  filters." Rows are keyed by run and job, since the "New today" view can mix runs.

### `years(r)`, `pct(x)`, `TIER_STYLE`, `EXP_SOURCE`
- Small formatters for the experience band, 2-decimal scores, tier colours and experience-source
  labels.

### `MatchRun()` (default export)
- **What it does:** reads the route params and URL query, runs the three queries, and lays out the
  page.
- **Side effects:** network requests; writes the URL query (with `replace`, so filter and page
  clicks do not add history entries).
- **Notes:**
  - `patch(changes)` sets or removes query keys (an array value writes a repeated key) and drops
    `page` unless the change is to `page`. It starts from `window.location.search`, not this
    render's search params: two quick clicks before a re-render would otherwise each start from the
    same old params, and the second would undo the first.
  - Results load only when the run's status is `ok`; the query for the hidden view is not run.
  - Unchecking every tier writes no `tier` key, which brings back the A and B default.

## Data in and out

- Reads and writes the URL query string. No writes to the backend.
