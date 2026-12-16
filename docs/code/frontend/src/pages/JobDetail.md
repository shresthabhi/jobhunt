# `frontend/src/pages/JobDetail.tsx`

**Source:** [JobDetail.tsx](../../../../../frontend/src/pages/JobDetail.tsx)
**In one sentence:** the page for one job (`/jobs/:id`): every normalised field, the description rendered safely, and the files stored on disk for it.

## What it does

It shows what the backend stored for one posting, so an operator can check an adapter's output. The
header has the title, company (link to the Jobs page filtered to that company), raw location, and a
"closed" tag if inactive. Buttons link to the apply URL and, if different, the source URL.

A grid lists Posted, Closes, Workplace, City, State, Country, Experience, Employment type, Salary,
Department, Team and Source; any missing value shows as "not stated" (nothing is guessed).
Workplace shows a teal "Remote" badge (`RemoteBadge` from [ui.tsx](../components/ui.md)) for remote
jobs; hybrid and onsite stay plain capitalised text. If a date could not be parsed, the original
text is shown in quotes "(as written)". Experience falls back to
"min–max years" built from the numeric fields, with `?` for a missing end.

The description is the stored HTML, cleaned first; otherwise the plain text; otherwise "The source
didn't include a description." A side panel lists stored files (job.json, description files, raw
response, attachments) with sizes and links, any attachment download errors, the job ID at the source,
first/last seen times, and a link to the company's careers page.

## Where it fits

- Route `/jobs/:id` in [App.tsx](../App.md); reached from [Jobs](Jobs.md) rows.
- Backend: `GET /jobs/{id}` and `GET /jobs/{id}/files/{name}` in
  [api/jobs.md](../../../backend/jobhunt/api/jobs.md). Files live under `data/jobs/...`, written by
  [storage.md](../../../backend/jobhunt/storage.md).
- Styles: `.prose-job` from [index.css](../index.md).

## API calls

| Call | Purpose |
|---|---|
| `GET /jobs/{id}` | The full `JobDetail` record (query key `['job', id]`). |
| `GET /jobs/{id}/files/{name}` | Plain links opening a stored file in a new tab; each path segment is URL-encoded. The backend serves HTML/JS/SVG as plain text with a sandbox policy, so scraped files cannot run. |

## Functions and classes

### DOMPurify hook (module level)
- **What it does:** after cleaning, every `<a>` gets `target="_blank"` and `rel="noopener noreferrer"`,
  so description links open in a new tab and cannot control this page.
- **Side effects:** registers a global hook on the DOMPurify library once, when the module loads.

### `sanitize(html) -> string`
- **What it does:** cleans scraped HTML with an allow-list: only formatting tags (`p`, `br`, lists,
  `b/strong/i/em/u`, headings, `a`, `blockquote`, `pre`, `code`, tables, `div`, `span`, `hr`,
  `sub`, `sup`), only the `href` attribute, and only `http(s):` or `mailto:` links. Scripts, styles,
  forms, iframes, images and inline event handlers are removed.
- **Why:** the HTML comes from third-party sites; this stops it running code in the console.

### `fmtSize(n) -> string`
- **What it does:** bytes as "B", "KB" or "MB" with one decimal.

### `JobDetail()` (default export)
- **What it does:** loads the job, sanitises the description once per change (`useMemo`), and renders
  the layout above. "← Back" goes to the previous browser page.
- **Side effects:** one network request.
