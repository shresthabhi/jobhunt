# `frontend/src/lib/lastVisit.ts`

**Source:** [lastVisit.ts](../../../../../frontend/src/lib/lastVisit.ts)
**In one sentence:** remembers when this browser last opened the console so the Jobs page can mark jobs first seen since then as "new"; also parses backend timestamps as UTC.

## What it does

Two browser stores are used. `localStorage` (kept across browser restarts) holds
`jobhunt.lastVisit`, the time of the latest visit. `sessionStorage` (cleared when the tab/browser
session ends) holds `jobhunt.visitBaseline`, the "new since" point for this session. On the first
call in a session the previous visit time becomes the baseline and the last-visit time is moved to
now. Later calls in the same session (for example after a reload) reuse the pinned baseline, so
reloading does not make everything "seen".

All times are UTC ISO strings. If storage is blocked (private mode, disabled cookies), reads return
`null` and writes are ignored, so the feature simply shows no "new" markers.

## Where it fits

- Used by [Jobs](../pages/Jobs.md) (banner, "new" badges, "Mark all seen").
- `utc()` is used by [ui.tsx](../components/ui.md) and [LiveScrape](../pages/LiveScrape.md).
- Nothing is sent to the backend except as the `seen_after` filter on `GET /jobs`.

## Functions and classes

### `visitBaseline() -> string | null`
- **What it does:** returns this session's baseline. If one is pinned in sessionStorage, returns it
  (an empty string there means "first visit" and returns `null`). Otherwise reads the previous visit
  from localStorage, pins it (or `''`) in sessionStorage, writes now as the new last visit, and returns
  the previous value.
- **Side effects:** writes both storages on the first call of a session.

### `markAllSeen() -> string`
- **What it does:** sets both the baseline and last visit to now and returns that time.

### `utc(d) -> Date`
- **What it does:** the backend sends timestamps without a timezone suffix (they are UTC). This adds
  `Z` unless the string already ends with `Z` or a `±hh:mm` offset, so the browser does not treat them
  as local time.

### `isNewSince(firstSeen, baseline) -> boolean`
- **What it does:** true if there is a baseline and the job's `first_seen_at` is later than it.
