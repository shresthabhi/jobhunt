# `frontend/src/components/ui.tsx`

**Source:** [ui.tsx](../../../../../frontend/src/components/ui.tsx)
**In one sentence:** small shared display pieces and date helpers used by several pages.

## What it does

Collects the bits that more than one page needs: a badge, "Loading…" and error boxes, a safe way to
highlight search matches, consistent date formatting, a Prev/Next pager, a labelled field that
says "not stated" when a value is missing, a titled card with stat boxes, and a "Remote" badge. That last one reflects the project's data rule: a value
the source did not provide is shown as missing, never filled in.

## Where it fits

- Used by [Jobs](../pages/Jobs.md), [JobDetail](../pages/JobDetail.md),
  [Companies](../pages/Companies.md), [LiveScrape](../pages/LiveScrape.md),
  [Analytics](../pages/Analytics.md), [ScrapeHealth](../pages/ScrapeHealth.md),
  [Resumes](../pages/Resumes.md), [MatchRun](../pages/MatchRun.md).
- Depends on `utc()` from [lastVisit.ts](../lib/lastVisit.md) for parsing backend timestamps.

## Functions and classes

### `Badge({children, className})`
- **What it does:** a small rounded inline label. **Side effects:** none.
- **Notes:** used by [Resumes](../pages/Resumes.md), [MatchRun](../pages/MatchRun.md) and
  `RemoteBadge` below.

### `Loading({label = 'Loading…'})`
- **What it does:** grey placeholder text while data loads.

### `ErrorBox({error})`
- **What it does:** red box with the error's message (or its string form). Errors thrown by
  `api()` look like `"404: Job not found"` ([api.ts](../lib/api.md)).

### `Snippet({text})`
- **What it does:** renders a search snippet from `GET /jobs`. The backend marks matched words by
  wrapping them in `⟦ ⟧` inside plain text; this splits on those markers and renders matches as
  yellow `<mark>` elements and the rest as plain text with whitespace collapsed. Clamped to 2 lines.
- **Notes:** because the snippet is plain text, not HTML, nothing from the scraped page can run as
  code here.

### `fmtDate(d) -> string | null`
- **What it does:** formats a date-only string like `"2026-11-27"` as e.g. "27 Nov 2026" in the
  browser's locale. **Returns** `null` for empty input.
- **Notes:** builds the date from its parts in local time, so the day never shifts because of the
  viewer's timezone.

### `fmtDateTime(d) -> string`
- **What it does:** formats a backend timestamp as medium date + short time in local time; `'—'`
  when empty. Uses `utc()` because backend timestamps carry no timezone but are UTC.

### `ago(d) -> string`
- **What it does:** "5m ago" (minimum 1m), "3h ago", "4d ago" relative to now.

### `Pager({page, pageSize, total, onPage})`
- **What it does:** "← Prev · Page X of Y · Next →". Hidden when there is only one page. Buttons are
  disabled at the ends; clicking calls `onPage(newPage)`.

### `Field({label, value})`
- **What it does:** a definition-list entry (label above value). Empty values (`null`, `undefined`,
  `''`) display as italic grey "not stated".

### `Card({title, children, aside})`
- **What it does:** a white bordered section with a small heading. `aside` (text or elements) is
  shown in small grey type at the right of the heading.
- **Notes:** moved here unchanged from `pages/Resumes.tsx`, where it was local, so
  [MatchRun](../pages/MatchRun.md) can use it too.

### `Stat({label, value})`
- **What it does:** a grey box with a small label above a large value; `'—'` when the value is
  `null` or `undefined`.
- **Notes:** moved here from `pages/Resumes.tsx` together with `Card`.

### `RemoteBadge({workplace})`
- **What it does:** a teal "Remote" badge when `workplace` is exactly `'remote'`; renders nothing
  for any other value, including `hybrid`, `onsite` and `null`.
- **Notes:** used on the [Jobs](../pages/Jobs.md) rows, the [JobDetail](../pages/JobDetail.md)
  Workplace field and [MatchRun](../pages/MatchRun.md) result rows. Jobs and JobDetail still show
  hybrid and onsite as plain text themselves.
