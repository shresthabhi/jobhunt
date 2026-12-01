# `backend/jobhunt/discovery/browser.py`

**Source:** [browser.py](../../../../../backend/jobhunt/discovery/browser.py)
**In one sentence:** Opens one web page in a real headless browser (Playwright) and records everything discovery needs as evidence: links, iframes, scripts, forms, URLs in the HTML, background network calls, and any JSON responses that contain job lists.

## What it does

Many careers pages build their job list with JavaScript, so a plain HTTP download shows nothing. `visit()` loads the page in Chromium via Playwright (a library that drives a real browser from code), waits for it to settle, scrolls to the bottom to trigger lazy-loaded widgets, and, if no job API call has been seen yet, clicks one visible "Open jobs" / "View all openings" style button. It then collects:

- every link (with its text), iframe, script and form URL, including those inside child frames;
- every `http(s)://` URL that appears anywhere in the HTML;
- the first 400 network requests (method, URL, resource type);
- background XHR/fetch calls whose path looks like a jobs API (`.../api/.../jobs`, `wday/cxs`, `/postings.json`, ...);
- JSON responses that contain a job-like list (via [jobjson.py](jobjson.md)), with a sample item;
- the page title and first 4000 characters of visible text.

It also detects when a page is not really the site: a bot-protection page ("Just a moment", "Access denied"...), a captcha, an empty 401/403/429 response, a login wall, a 5xx error or a maintenance redirect.

Before opening anything, `visit` refuses forbidden job boards (LinkedIn, Naukri, Indeed, Glassdoor) and checks robots.txt through the shared [PoliteClient](../crawl/polite.md). The page load waits on the same per-domain limiter as HTTP requests.

The module also has helpers that pick which link to follow next: careers-looking links on a homepage, "view all jobs" links on a careers page, and links that look like individual job postings.

## Where it fits

- Called by [discover.py](../discover.md) (`visit`, `careers_links`, `listing_links`, `html_job_links`, `PageObs`) and by [tools/inspect_site.py](../tools/inspect_site.md) (`visit`, `listing_links`).
- Uses [crawl/polite.py](../crawl/polite.md) (`client.robots.check`, `client.limiter.wait`, `rate_key`), [jobjson.py](jobjson.md) (`find_job_list`, `total_hint`, `NON_JOB_URL`), [platforms.py](platforms.md) (`is_forbidden_host`).
- The caller owns the browser context (user agent, viewport, request blocking of images/fonts and forbidden hosts).

## Functions and classes

### Constants
- `NAV_TIMEOUT_MS = 30_000` (page load), `IDLE_TIMEOUT_MS = 12_000` (wait for network to go quiet), `MAX_JSON_BYTES = 5_000_000` (larger responses are not parsed).
- `IGNORED_NETWORK_HOSTS`: analytics, ads, chat widgets, cookie banners, video and social hosts (Google Analytics, Hotjar, Intercom, OneTrust, YouTube, ...) whose traffic is ignored.
- `PAGE_SCRIPT`: JavaScript run inside the page to collect links (absolute URL + up to 100 chars of text), iframes, scripts, forms, body text, whether a password field exists, and the title.
- `JOB_API_PATH`: regex for API-looking job URLs.
- `URL_IN_HTML`: regex for `http(s)://...` inside HTML.
- `BLOCK_TITLES`: titles of common bot-protection pages. `CAPTCHA_HOSTS`: Cloudflare challenges, hCaptcha, reCAPTCHA frames.
- `LISTING_CONTROL`: exact labels such as "Open positions", "View all jobs", "Current openings", "Search jobs".
- `CAREERS_TEXT`, `CAREERS_HREF`: words in link text / path that suggest a careers page. `SKIP_HREF`: `mailto:`, `tel:`, `javascript:` and links to PDFs, images, zips, Word files.
- `JOB_LINK`: paths like `/jobs/<something>` or query parameters like `?jobId=`, `gh_jid=`.

### `class JsonHit` (dataclass)
- A JSON response containing a job list: `url`, `method`, `post_data` (first 4000 chars), `status`, `json_path`, `items` (list length), `total` (reported total), `sample_keys` (first item's keys, up to 60), `sample` (first item with long values replaced by `"<truncated>"`).

### `class PageObs` (dataclass)
- Everything observed on one visit: `requested_url`, `final_url`, `status`, `title`, `links` (list of `(url, text)`), `iframes`, `scripts`, `forms`, `html_urls`, `network` (`(method, url, resource type)`), `json_hits`, `job_api_calls` (`(method, url, post data)`), `text`, `blocked` (reason), `error` (reason), `skipped` (robots or forbidden host).

### `async _read_json(resp, hits) -> None`
- Response handler. Considers only XHR/fetch responses, not from ignored hosts, not on `NON_JOB_URL` paths, with a JSON/JavaScript/plain-text content type, at most 5 MB. If `find_job_list` finds a job list, appends a `JsonHit`. Any parse or browser error is silently ignored.

### `detect_block(obs, has_password) -> str | None`
- Returns a reason when the page is a bot wall (title match), a captcha with little text, an HTTP 401/403/429 with little text (< 300 chars), or a short page with a password field whose path/title mentions login/sign in/SSO/auth. Else `None`.

### `async visit(context, client, url, html_dir=None, label="page") -> PageObs`
- **Steps:**
  1. Forbidden host -> `skipped`. robots.txt refusal -> `skipped`, except "robots.txt unreachable" (DNS/TLS/timeout), which is reported as `error = "host unreachable: ..."` because the host is down rather than refusing.
  2. Open a new page; listen to requests (record network and job-API-looking calls) and responses (parse JSON in background tasks).
  3. Wait on the domain limiter, navigate (`domcontentloaded`, 30 s), wait up to 12 s for network idle, scroll to the bottom and wait again briefly.
  4. If nothing job-like was seen yet, `_click_listing_control`.
  5. Run `PAGE_SCRIPT` in the main frame and every child frame (child frame URLs are added to `iframes`), keep at most 1500 links and 3000 HTML URLs.
  6. Save the HTML to `html_dir/<label>.html` if a folder was given.
  7. Set `blocked`, or `error` for HTTP >= 500 or a "maintenance" final URL.
  8. Navigation timeout or other browser errors become `error`. Always waits for pending JSON tasks and closes the page.
- **Returns:** the `PageObs`.
- **Side effects:** browser traffic to the site; may write one HTML file.

### `async _click_listing_control(page) -> None`
- Looks at up to 5 elements whose text matches `LISTING_CONTROL`, clicks the first visible one that is not a link to another host or a forbidden board, then waits for the network to settle. Errors are ignored.

### `careers_links(obs, site_url) -> list[str]`
- Same-site links (same registrable domain) that look like a careers page, best first. Text match scores 3, path match 2. Skips the current page, forbidden hosts and `SKIP_HREF` links.

### `listing_links(obs) -> list[str]`
- Same-host links whose text exactly matches `LISTING_CONTROL` (the "full job list" link), excluding the current page, without duplicates.

### `html_job_links(obs) -> list[str]`
- Distinct links that look like individual job postings (`JOB_LINK`), excluding the current page, forbidden hosts and `SKIP_HREF` links. Discovery uses "3 or more" as evidence of an HTML job list.

## Data in and out

- **Network:** the page and whatever it loads (images, media and fonts are blocked by the caller's route filter); robots.txt via the polite client.
- **Files:** optional `<html_dir>/<label>.html` (discover.py uses `data/cache/pages/<slug>/pN.html`).
- **DB:** none.

## Gotchas and limits

- robots.txt is checked for the page URL only. Sub-requests the page itself makes (scripts, XHR) are made by the browser and are not checked or rate-limited individually.
- Only the first 400 network requests and 50 job-API-looking calls are kept.
- The "click a listing button" step clicks at most one control, and only when no job JSON or API call was seen.
- JSON responses whose content type is something else (e.g. `text/html` carrying JSON) are not parsed.
