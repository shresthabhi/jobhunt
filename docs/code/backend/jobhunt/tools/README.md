# `backend/jobhunt/tools/`

Developer and maintenance command-line tools. Nothing in the API or the scraper calls them; they are run by hand with `uv run python -m jobhunt.tools.<name>`.

| File | Summary |
|---|---|
| [__init__.py](__init__.md) | Empty package marker. |
| [inspect_site.py](inspect_site.md) | Investigate one company's site through the polite crawler: `fetch` (HTML), `render` (headless browser with job-JSON capture) or `json` (call an endpoint), with a printed report. |
| [retime_log_runs.py](retime_log_runs.md) | One-off repair: rebuild per-company durations for old scrape runs from `scrape.log` finish times and macOS sleep logs. |
