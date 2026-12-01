# `backend/jobhunt/tools/inspect_site.py`

**Source:** [inspect_site.py](../../../../../backend/jobhunt/tools/inspect_site.py)
**In one sentence:** A command-line helper for a developer investigating where one company's jobs live: it fetches or renders a page (or calls a JSON endpoint) through the same polite crawler and prints a compact report.

## What it does

When discovery cannot classify a company, or a new adapter is being written, someone needs to look at the site by hand. This tool does that with the project's own crawler, so it obeys robots.txt, the per-domain delay (about one request per second), the disk cache and the honest User-Agent. LinkedIn, Naukri, Indeed and Glassdoor are refused before anything is fetched.

```
uv run python -m jobhunt.tools.inspect_site fetch  <url>   # plain HTTP GET of a page
uv run python -m jobhunt.tools.inspect_site render <url>   # real browser: links + job-like JSON calls
uv run python -m jobhunt.tools.inspect_site json   <url> [--post '{"k":"v"}' | --form '{"k":"v"}']
```

- **fetch**: GETs the page as HTML and prints status, final URL, title, size, ATS signals (which job platform the URLs point to), whether the page has schema.org `JobPosting` JSON-LD (structured job data embedded in the page), up to 40 job-looking links, iframes, and the first 3000 characters of page text.
- **render**: loads the page in headless Chromium via [discovery/browser.py](../discovery/browser.md) `visit` and prints status, any blocked/error/skipped reason, ATS signals (including network calls), iframes, up to 8 JSON responses containing job lists (with request body, JSON path, item count, total and keys), job-API-looking calls whose body was not read, "view all jobs" links, job-looking links and page text.
- **json**: GET, or POST with a JSON body (`--post`) or form data (`--form`), and prints status, final URL, content type, size and a shortened view of the JSON (first item of each list, strings cut to 120 chars, first 40 keys per object), or the first 1500 characters if it is not JSON.

## Where it fits

- Standalone developer tool; nothing in the app calls it.
- Uses [crawl/polite.py](../crawl/polite.md) (`PoliteClient`, `RobotsDisallowed`), [discovery/platforms.py](../discovery/platforms.md) (`detect_signals`, `is_forbidden_host`), [discovery/browser.py](../discovery/browser.md) (`visit`, `listing_links`), [adapters/schema_org.py](../adapters/schema_org.md) (`job_posting`), [discover.py](../discover.md) (`_browser_ua`), [settings.py](../settings.md).
- HTML parsing with selectolax (a fast HTML parser).

## Functions and classes

### `JOBY`
- Regex for job-looking link paths (`/jobs`, `/careers`, `/openings`, `/positions`, `/vacanc`, `/requisition`, `/apply` followed by `/ ? # = -`).

### `_short(o, depth=0)`
- Shrinks JSON for printing: dicts keep their first 40 non-empty keys, lists show their first item plus `"...N items"`, strings are cut to 120 characters.

### `_signals(urls) -> list[str]`
- Runs `detect_signals` on each URL and returns one line per platform: `"<platform> token=<token>  <- <url>"`.

### `_report_html(url, final, status, html) -> None`
- Prints the `fetch` report described above.

### `async fetch(url) -> None`
- `get_html` through a `PoliteClient`; prints "ROBOTS DISALLOWED" on refusal, else the HTML report.

### `async get_json(url, post, form) -> None`
- The `json` command.

### `async render(url) -> None`
- Launches Chromium with the same user agent, viewport (1366x900) and locale (`en-IN`) as discovery, blocks images, media, fonts and forbidden hosts, calls `visit`, closes the browser and prints the report.
- **Side effects:** writes the rendered HTML to `/tmp/jobhunt-inspect/inspect.html`.

### `main()`
- Reads `sys.argv`: command and URL are required (else prints usage, exit code 2). Refuses forbidden boards. Unknown commands print usage and exit 2.

## Data in and out

- **Network:** the given URL (and, for `render`, whatever the page loads), plus robots.txt.
- **Files:** HTTP cache under `data/cache/http/`; `/tmp/jobhunt-inspect/inspect.html` for `render`.
- **DB:** none.
- **Output:** printed to the terminal.

## Gotchas and limits

- `_signals` de-duplicates by comparing the first word of earlier lines with the full platform name, so multi-word platforms ("Zoho Recruit", "SAP SuccessFactors", "Oracle HCM", "Breezy HR", ...) can be printed more than once.
- Responses come from the polite client's cache when fresh (12-hour default TTL), so a repeated `fetch` within that time does not hit the site again.
- In `render`, if `visit` raises, the browser is not explicitly closed (the Playwright context manager still shuts it down on exit).
- `/tmp/jobhunt-inspect` is a fixed path outside the project's `data/` folder.
