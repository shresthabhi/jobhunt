# `backend/jobhunt/adapters/generic_browser.py`

**Source:** [generic_browser.py](../../../../../backend/jobhunt/adapters/generic_browser.py)
**In one sentence:** A last-resort, config-driven adapter that opens a company's careers page (in a headless browser if needed), collects links that look like job pages, and reads each job page's schema.org data.

## What it does

Some careers sites have no known ATS (applicant tracking system: the software companies use to post jobs) and no JSON API; their job list only appears after JavaScript runs. For these, a YAML file `adapters/custom_configs/{slug}.yaml` with `type: browser` names the list page and a regex (a text pattern) that identifies job-page links.

The adapter loads the list page, either rendered with Playwright (a library that drives a real Chromium browser without a window) or with a plain HTTP GET, and collects every link matching the regex. It can follow more list pages. Then it fetches each job page and extracts data in this order: schema.org JobPosting (standard machine-readable job data, as JSON-LD or microdata), then CSS selectors from the config, then the `<h1>` for the title. A job page with neither schema.org data nor reviewed selectors is skipped rather than guessed. Links on the job page to `.pdf`, `.doc(x)` or `.txt` files are recorded as attachments (up to 5).

One shared browser process is started on first use and reused for all companies in a run; `shutdown_browser()` closes it at the end.

## Where it fits

- Picked by [registry.py](registry.md) when a `type: browser` config exists for the slug. `priority = 10`: tried after every other adapter.
- Called by [scrape.py](../scrape.md); `scrape.py` calls `shutdown_browser()` when the run ends. Attachments are downloaded by scrape and stored by [storage.py](../storage.md).
- Uses `load_config` from [custom_json.py](custom_json.md), `job_posting` and `posting_location` from [schema_org.py](schema_org.md), `is_forbidden_host` from [discovery/platforms.py](../discovery/platforms.md) (links on excluded hosts are ignored), `browser_user_agent` from [settings.py](../settings.md), and the `PoliteClient`'s robots checker and rate limiter ([crawl/polite.py](../crawl/polite.md)).
- Many `type: browser` configs are written by `gen_browser_configs.py` (marked `auto_generated: true`).

## Functions and classes

### `PAGE_GUARD = 1000`
Maximum list page number (a guard against sites that repeat pages forever, not a job cap).

### Module state `_PW`, `_BROWSER`
The shared Playwright instance and Chromium browser.

### `async shutdown_browser() -> None`
Closes the browser and Playwright, ignoring errors, and resets the globals.

### `class GenericBrowserAdapter`
`name = "generic_browser"`, `priority = 10`. Run attributes: `last_note`, `partial`.

#### `can_handle(company)`
A `type: browser` config exists.

#### `async _get_browser()`
Starts Playwright/Chromium if not running (or disconnected).

#### `async _render(client, url) -> (final_url, html)`
Test hooks: if the client has `rendered()` (fixture replay), returns the recorded page; if it has `save_rendered()` (fixture recording), saves the live render. Otherwise calls `_render_live`.

#### `async _render_live(client, url)`
Checks robots.txt (raises `RobotsDisallowed` if refused), waits for the rate limiter, opens a fresh browser context (user agent from settings, locale `en-IN`), loads the page (30 s timeout), waits up to 12 s for the network to go quiet, scrolls to the bottom and waits 1.5 s (to trigger lazy loading), and returns the final URL and HTML.

#### `async fetch_jobs(company, client) -> list[RawJob]`
1. Load config; compile `job_link_regex`.
2. `collect(url)`: render (or GET, when `render_list: false`; non-200 -> `AdapterError`) the list page, resolve every `<a href>` against the final URL, drop `#fragments`, keep matching links not on forbidden hosts, de-duplicated. Returns how many were new.
3. Collect `list_url`; if `paging.url` is set and links were found, collect pages `start` (default 2) up to 1000, filling `{page}` and `{offset}` = `(page - 1) * size`, stopping at the first page that adds no new links.
4. No links -> `AdapterError`.
5. For each link: render it (`render_detail: true`) or GET it (`detail=True`; non-200 or robots refusal counts as a fetch failure). Extract schema.org JobPosting. Skip the page if there is none and the config has no `selectors.title`.
6. `RawJob`: `source_id=None`, `source_url` = link, `listing` = the JobPosting dict (or `{}`), `page_html` = the page, `attachments` = up to 5 document links.
7. `partial = True` if any job page failed to fetch. If links existed but none produced a job -> `AdapterError` asking for reviewed selectors.

#### `normalize(raw, company) -> Job`
See mapping.

## Config reference (`type: browser`)

| Key | Required | Meaning |
|---|---|---|
| `type` | yes | `browser` |
| `list_url` | yes | the page that lists jobs |
| `job_link_regex` | yes | regex a link must match (searched, so anchor with `^` if needed) |
| `render_list` | no, default `true` | `false`: list pages are server-rendered; use a plain GET |
| `render_detail` | no, default `false` | `true`: render job pages with the browser too |
| `paging` | no | `{url, start (default 2), size}`; `url` uses `{page}` or `{offset}` (= `(page - 1) * size`) |
| `selectors` | no | CSS selectors used when a page lacks schema.org data: `title`, `location`, `department`, `posted_date`, `description`. Having `title` marks the selectors as reviewed, which lets pages without schema.org data through. |

Keys `evidence` and `auto_generated` are documentation only. A `max_jobs` key present in one config is not read by the code (see report).

### Example

```yaml
type: browser
list_url: https://example.com/careers
job_link_regex: '^https://example\.com/careers/job/[^/?#]+'
render_list: true
render_detail: false
paging:
  url: https://example.com/careers?page={page}
  start: 2
selectors:
  title: h1
  location: .job-location
  department: .dept
  posted_date: .posted
  description: .job-description
```

## Data in and out

| Job field | Source (`p` = schema.org JobPosting, `sel` = selectors) |
|---|---|
| `job_id` | `p.identifier` (or its `value`), else the first run of 4+ digits in the URL path, else a hash of company + URL |
| `role_title` | `p.title`, else `sel.title` |
| `department` | `sel.department` |
| `posted_date` | `p.datePosted` (ISO); else `sel.posted_date` parsed only if unambiguous ("5 Nov 2026") |
| `closing_date` | `p.validThrough` |
| location | `posting_location(p)`, else `sel.location`, then `parse_location` |
| `workplace_type` | from the location text, else remote when `p.jobLocationType == "TELECOMMUTE"` |
| `employment_type` | `p.employmentType` when it is a single string |
| `description_html` | `p.description`, else the inner HTML of `sel.description` |
| `apply_url` | `p.url`, else the page URL |
| `attachments` | up to 5 linked documents |
| `source_platform` | `"Custom (HTML)"` |

Left null: `team`, salary, experience (unless the shared `finalize_job` finds it in the title or description).

## Gotchas and limits

- Rendering is slow (up to about 45 s per page); `render_detail: true` multiplies that by the number of jobs.
- When a page has schema.org data, selectors act only as fallbacks: title, description and posted date fall back to them if the JobPosting lacks those fields, `department` always comes from the selector, but the selector `location` is never used (location comes only from the JobPosting, even if it has none).
- `job_id` from the "4+ digits in the path" rule can collide if a site's URLs contain other numbers (e.g. a year).

## Opening job pages from a list

`_open_job_pages` serves lists whose cards lead to a job page and where going back lands on page 1
(ManpowerGroup, `paging.open_card.page_links`). It opens each card that isn't already stored, checks the job
number on the page, notes its address, text and `values` on the card, then returns to the same list page
through the pager's numbers (`_go_to_page`).
