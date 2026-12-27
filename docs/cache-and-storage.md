# Cache and on-disk storage

This page explains everything the scraper keeps on disk outside the database: what each folder
holds, how files are named, what is inside them, how long they are trusted, and the edge cases
the code handles. All numbers were measured on 2026-12-10 against the local `data/` folder
(64,128 jobs in the database, 52,509 active, 738 companies).

## 1. The three places data is written

| Folder | Size | Files | What it is | Who reads it back |
|---|---|---|---|---|
| `data/cache/http` | 5.5 GB | 43,473 | Every HTTP response the scraper received, saved whole | `PoliteClient.request` in `crawl/polite.py`, on every request |
| `data/jobs` | 4.6 GB | ~280k | One folder per job: normalised fields, description, raw source record, sometimes the page HTML and linked PDFs | Nothing during a scrape. It is an archive for humans and debugging |
| `data/cache/pages` | 416 MB | 1,037 | HTML pages rendered by a real browser during **company discovery** | `discover.py` (skips fresh results) and `adapters/gen_browser_configs.py` |
| `data/attachments` | (new) | one per distinct file | Files linked from job postings (mostly PDFs), one copy per content, linked from each job (§4.5) | The job API (`GET /jobs/{id}/files/attachments/...`) |

Only `data/cache/http` is a cache in the strict sense: data read back to avoid repeating a
network request. `data/jobs` is an archive. `data/cache/pages` is discovery working data.

---

## 2. `data/cache/http`: the HTTP response cache

### 2.1 Folder structure

```
data/cache/http/
├── 00/
│   ├── 00a3…e1.json
│   └── …
├── 01/
│   └── …
…
└── ff/
```

* Every file name is a SHA-256 hash (64 hex characters) plus `.json`.
* The first two characters of the hash become the subfolder name, so there are at most 256
  subfolders (`00` … `ff`). This only keeps any one folder from holding tens of thousands
  of files. It carries no meaning.
* The folder is flat by design. **Nothing in the path tells you which company, adapter or
  job a file belongs to.** You have to open a file and read its `url` to know.

### 2.2 How the file name (cache key) is built

`PoliteClient._cache_path` hashes this string:

```
"{METHOD} {URL} {BODY}|{ACCEPT}"
```

| Part | Meaning |
|---|---|
| `METHOD` | The HTTP method: `GET` (read a page) or `POST` (send a body and read the answer). Most adapters use `GET`. Workday's listing (`…/wday/cxs/…/jobs`) and some custom JSON APIs use `POST`. |
| `URL` | The full URL including the query string. `?page=1` and `?page=2` are different files. |
| `BODY` | For a POST, the JSON or form body, serialised with sorted keys so that `{a,b}` and `{b,a}` produce the same key. Empty for a GET. Different offsets or facet filters in a Workday POST body produce different files. |
| `ACCEPT` | The `Accept` request header. `client.get()` and `client.get_html()` on the same URL are stored separately, because some sites return JSON or HTML depending on this header. |

Consequence: the cache is keyed by **request**, not by **job**. The same job reached through
two URLs (for example with a tracking query string) is stored twice.

### 2.3 What is inside one file

Each file is one JSON object, the serialised `CachedResponse` dataclass (`crawl/polite.py`):

```json
{
  "url": "https://gehc.wd5.myworkdayjobs.com/wday/cxs/gehc/GEHC_ExternalSite/job/…_R4047862-1",
  "status_code": 200,
  "headers": {
    "date": "Fri, 04 Dec 2026 20:11:39 GMT",
    "content-type": "application/json"
  },
  "text": "{\"jobPostingInfo\":{\"id\":\"50be1cfe…\",\"title\":\"Senior Engineer …\", …}}",
  "from_cache": false
}
```

| Field | Values it can hold |
|---|---|
| `url` | The final URL **after redirects**, so it can differ from the URL that was requested. |
| `status_code` | Only these are written: any 2xx (in practice 200, and sometimes 202) and 404. 3xx is followed rather than stored. 429, 5xx and other 4xx are never written. A 404 is stored so a deleted job page is not requested again until the TTL runs out. |
| `headers` | At most four response headers, lower-cased: `content-type`, `date`, `etag`, `last-modified` (`_KEPT_HEADERS`). All others are dropped. |
| `text` | The **whole response body** as text: a full HTML page, or a full JSON document. This is why files are large. |
| `from_cache` | Always `false` on disk. Set to `true` in memory when a file is served from the cache. |

Measured sizes:

* The average file is ~180 KB.
* Some sites are far larger. Zoho Recruit detail pages average ~1.8 MB per file (561 files,
  1.0 GB). `www.apple.com` averages ~8 MB per file (67 files, 545 MB).

### 2.4 How long a file is trusted ("young enough")

A file is fresh while `now - file modification time < TTL`. Two TTLs exist:

| TTL | Applies to | Where it is set | Value used by scrapes |
|---|---|---|---|
| `cache_ttl` | Every request **not** marked `detail=True`: listing pages, search APIs, robots-like JSON | `scrape.py` `--cache-ttl` (default `3600` s). Passed to `PoliteClient(cache_ttl_seconds=…)`. The scheduler and API never pass a different value. On `--resume`, the value stored in the run's `options` is reused (`scrape.py:229`). | **1 hour** |
| `detail_ttl` | Requests made with `detail=True`: one job's detail page | `config.yaml` → `crawl.detail_cache_hours` (default `72`). Read in `PoliteClient.__init__`. The code forces `detail_ttl ≥ cache_ttl`. | **72 hours** |

Other callers set their own `cache_ttl`:

| Caller | TTL | Why |
|---|---|---|
| `PoliteClient` default (if nobody passes one) | 12 h | Library default. No scrape uses it. |
| `discover.py` | 6 h | Re-running discovery the same day reuses probes. |
| `adapters/record_fixture.py` | 0 | Recording test fixtures must hit the live site. |
| `discovery/probes.py`, Workday paging re-check | `use_cache=False` on single requests | These must see the live answer. |

The 15 adapters that pass `detail=True`: `workday`, `phenom`, `smartrecruiters`, `eightfold`,
`oracle_hcm`, `successfactors`, `darwinbox`, `workable`, `zoho_recruit`, `peoplestrong`,
`ripplehire`, `pyjamahr`, `custom_json`, `html_cards` (2 places), `generic_browser`.

### 2.5 What happens on each request

```
request(method, url, body, accept, detail?)
 │
 ├─ cache file exists and use_cache?
 │    ├─ age < TTL ──────────────► return stored copy (no network). Counted as a cache hit.
 │    └─ age ≥ TTL and status 200 ─► remember it as "stale"
 │
 ├─ robots.txt check (raises RobotsDisallowed if blocked)
 ├─ wait for the per-domain rate limiter
 ├─ send the request; if stale had etag / last-modified, add If-None-Match / If-Modified-Since
 │
 ├─ 304 Not Modified ──────────► touch the file (resets its age) and return the stored copy
 ├─ 429 / 503 ─────────────────► pause the whole host, back off, retry (not saved)
 ├─ other 5xx ─────────────────► back off, retry (not saved)
 ├─ 2xx or 404 ────────────────► overwrite the file, return
 └─ other 4xx ─────────────────► return without saving
```

### 2.6 Why it grows without limit

* **No code ever deletes a file.** Expired files are kept on purpose so step "stale" above
  can send `If-None-Match` / `If-Modified-Since`.
* **That revalidation rarely works.** In a random sample of 3,000 files, 40 had an `etag` and
  70 had a `last-modified`. So about 97–98% of expired files can never be revalidated, and are
  pure dead weight.
* Age profile on 2026-12-10:

  | Age | Files | Size |
  |---|---|---|
  | < 6 h | 0 | 0 |
  | 6 h – 1 day | 4,219 | 0.6 GB |
  | 1 – 3 days | 21,179 | 3.3 GB |
  | 3 – 7 days | 6,695 | 0.7 GB |
  | ≥ 7 days | 11,380 | 1.2 GB |

  Everything older than 3 days (1.9 GB) is past both TTLs and will never be served again
  except by the rare 304 path.

  **2026-12-10:** the 18,075 files older than 72 hours (1.86 GB) were deleted by hand. The
  cache went from 5.5 GB / 43,473 files to 3.7 GB / 25,398 files. There is still no automatic
  deletion, so it will grow again.

* Largest hosts by cache size:

  | Host / platform | Files | Size |
  |---|---|---|
  | careers.wipro.com | 8,173 | 1,130 MB |
  | Zoho Recruit (all tenants) | 561 | 1,007 MB |
  | www.apple.com | 67 | 545 MB |
  | careers.nttdata.com | 1,760 | 361 MB |
  | SmartRecruiters | 2,717 | 335 MB |
  | careers.quest-global.com | 1,523 | 180 MB |
  | Greenhouse | 178 | 162 MB |
  | careers.cyientdlm.com | 80 | 143 MB |
  | apply.careers.hsbc.com | 1,729 | 140 MB |
  | Oracle HCM (all tenants) | 5,591 | 87 MB |

### 2.7 Special handling

* **Workday paging on resume** (`adapters/workday.py:295-325`). If a run reuses some listing
  pages from the cache and fetches others live, page 0 is re-fetched with `use_cache=False`.
  If the total or first page changed, the board moved while we were paging, so the offsets in
  the cached pages are no longer valid. `client.discard_cached_post()` deletes those cached
  pages and the result is marked partial (no jobs get closed).
* **Recording client** (`crawl/recording.py`). For test fixtures, a wrapper saves every
  response to a fixture folder and replays it later, bypassing `data/cache/http`.
* **Attachments** (`PoliteClient.download`) do **not** use the cache at all. See §4.5.

---

## 3. `data/cache/pages`: discovery renders, not adapter listings

A common misreading is that this folder holds every adapter's listing HTML. It does not.

* **Who writes it:** only `discover.py`. While working out which platform a company uses, it
  opens the careers page in a headless browser (Playwright) and saves what it rendered.
* **Layout:** `data/cache/pages/{company_slug}/p{N}.html`, where `p0` is the first page the
  browser visited for that company, `p1` the next, and so on. 674 company folders, 1,037 files.
* **Format:** plain rendered HTML. No JSON wrapper, no headers, no timestamp other than the
  file's modification time.
* **Who reads it:** `discover.py` (to avoid re-rendering on a re-run) and
  `adapters/gen_browser_configs.py`, a developer tool that drafts `type: browser` configs from
  this evidence.
* **Age:** 1,036 of 1,037 files date from November 2026, the last full discovery run.
* **Adapters never read or write this folder.** During a scrape:
  * API-based adapters (Greenhouse, Lever, Workday, …) never render pages.
  * `generic_browser` renders listing pages in Playwright **in memory only**. Its detail pages
    go to `data/cache/http` (when fetched by HTTP) and to `data/jobs/…/page.html`.

It only grows when you run discovery, so it is not part of the daily growth problem.

---

## 4. `data/jobs`: the per-job archive

### 4.1 Layout

```
data/jobs/{company_slug}/{job_dir}/
    job.json             all normalised fields + db_id, first_seen_at, last_seen_at, is_active, attachments
    description.txt      plain-text description (only if one exists)
    description.html     original description HTML (only if one exists)
    raw_response.json    {"listing": <list entry as received>, "detail": <detail payload or null>}
    page.html            the full fetched/rendered page (HTML-scraped jobs only)
    (attachments)        not stored here any more: job.json links to data/attachments/ (§4.5)
```

* `company_slug` comes from the `companies.slug` column (for example `3m`, `jio-platforms`).
* `job_dir` comes from `storage.job_dir_name(job_id)`:
  * Characters other than `A-Z a-z 0-9 . _ -` become `_`, leading/trailing `.` and `_` are
    stripped, and the result is cut to 80 characters.
  * If anything was changed (or the result is empty), an 8-character SHA-1 of the original ID
    is appended, so two IDs that clean to the same text never share a folder. Example:
    `R-123/45` → `R-123_45-1a2b3c4d`.
* The database row stores this path in `jobs.files_dir`.

### 4.2 How `job_id` is chosen per adapter

`job_id` is the identity of a job **within one company**. The database is unique on
(`company_name`, `job_id`). If an ID changes, the scraper sees a new job and closes the old one.

| Adapter | `job_id` comes from | Stable? |
|---|---|---|
| greenhouse | numeric job `id` from the board API | Yes |
| lever | posting UUID `id` | Yes |
| ashby | posting `id` | Yes |
| gem | posting `id` | Yes |
| workable | `shortcode` | Yes |
| recruiterbox | opening `id` | Yes |
| jazzhr | job `code` | Yes |
| keka | job `id` | Yes |
| klimb | posting `id` | Yes |
| freshteam | card `id` | Yes |
| zwayam | job `id` | Yes |
| kula | job id from the listing | Yes |
| tech_mahindra | `HdnJobCode` of the card | Yes |
| pyjamahr | job `id` | Yes |
| recruiterflow | `job_id` | Yes |
| peoplestrong | `jobCode` | Yes |
| ripplehire | job sequence number (`seq`) | Yes |
| darwinbox | job id from the listing | Yes |
| zoho_recruit | record id | Yes |
| phenom | job id from the search API | Yes |
| oracle_hcm | requisition id | Yes |
| eightfold | position id; with a `\|requisition` board token, `displayJobId` (a repeated one keeps the position id) | Yes |
| workday | `jobReqId` (for example `R4047862`), else Workday's internal posting id | Yes |
| smartrecruiters | job id from the listing, else the job URL | Mostly |
| successfactors | trailing number in the job URL (`…/1234567/`), else the whole URL | Mostly |
| custom_json | the field named in that company's YAML config (`custom_configs/*.yaml`) | Depends on the config |
| html_table | row `job_id` if the config extracts one, else `h` + hash(company, title) | Hash fallback is weak |
| html_cards | card `job_id` if the config extracts one, else `h` + hash(company, detail URL); if no per-job URL exists, hash(company, title + location) | Hash fallback is weak |
| generic_browser | schema.org `JobPosting.identifier` from the **detail page**, else a regex on the title (`title_id_regex`), else the first 4+ digit number in the URL path, else `h` + hash(company, URL) | Weak, and only known **after** the detail page is fetched |

"Weak" means the ID changes when the site changes something cosmetic. For example, editing a
title changes a title-based hash. The job then looks closed and a "new" job appears.

### 4.3 Which files each adapter produces

| Files | Produced by |
|---|---|
| `job.json`, `raw_response.json` | Every adapter, every job |
| `description.txt`, `description.html` | Every job whose source has a description (55,789 of 64,128 rows). Workday stores descriptions only for recent jobs (1,941 of 6,216), because it fetches details only for jobs posted in the last 7 days. |
| `page.html` | `generic_browser` (3,390 jobs) and `smartrecruiters` (2,424 jobs) |
| `attachments/` | `generic_browser` only (8,804 files, almost all PDF) |

Size by file type:

| File | Total |
|---|---|
| `attachments/` | 1,894 MB |
| `raw_response.json` | 755 MB |
| `job.json` | 685 MB |
| `page.html` | 614 MB |
| `description.html` | 365 MB |
| `description.txt` | 241 MB |

Size by adapter (top): `generic_browser` 2,310 MB, `greenhouse` 418 MB, `smartrecruiters`
383 MB, `successfactors` 328 MB, `phenom` 319 MB, `oracle_hcm` 183 MB, `custom_json` 168 MB.
The rest are under 100 MB each.

### 4.4 When files are rewritten

`storage.persist()` calls `_write_files()` for **every job that came with full data**, on
every run, even when nothing changed (the content hash is equal). Only `listing_only` jobs skip
it. They just get `last_seen_at` / `is_active` refreshed in `job.json`. So the archive is
rewritten daily, not only when jobs change.

### 4.5 Attachments: one copy per file

**Before (until 2026-12-10).** `scrape._download_attachments()` downloaded every PDF linked from
a job page into that job's own `attachments/` folder, without checking for an existing copy and
without the HTTP cache. Many career sites link the same company-wide PDFs (benefit guides,
privacy statements) from every posting:

| Company | Attachment files |
|---|---|
| jio-platforms | 6,145 |
| optum-unitedhealth-group | 1,460 |
| servicenow | 961 |
| cognizant | 184 (then ~3,500 after paging was added: 2 privacy PDFs on every job) |

Five identical PDFs were each stored ~1,229 times. Most of the 1.9 GB of attachments were copies
of a handful of files. The downloads also cost time: Cognizant's first full run spent about an
hour downloading the same two PDFs, one per second.

**Now.** `jobhunt/attachments.py` keeps one copy per distinct content:

```
data/attachments/{sha256[:2]}/{sha256}{.ext}
```

A job links to its files through its `attachments` list (the `jobs.attachments` column and
`job.json`):

```json
{"url": "https://careers.example.com/docs/TSPN_english.pdf", "name": "TSPN_english.pdf",
 "file": "attachments/3f/3f9c...e1.pdf", "sha256": "3f9c...e1", "size": 81234}
```

* **Same URL on many jobs:** downloaded once. A URL fetched in the last `detail_cache_hours`
  (72 h) by this process is linked again without a request.
* **Same bytes from different URLs:** downloaded per URL, but stored once (same hash, same file).
* **Failed download:** `{"url", "file": null, "error"}`. The job still saves.
* **Known jobs:** skipped jobs (§7) don't fetch their page, so their attachments aren't
  requested again either.
* **Job page:** `GET /jobs/{id}` lists linked files as `attachments/<name>`, and
  `GET /jobs/{id}/files/attachments/<name>` serves the stored copy. The frontend is unchanged.
* **Old copies:** `python -m jobhunt.tools.dedupe_attachments --db <db> [--db <db>] --apply`
  moves the per-job copies into the store, relinks every database and `job.json`, and deletes
  the copies. Pass every database that uses this `data/` folder in one run. The old-to-new
  path mapping is kept in `data/attachments/legacy_map.json`.

---

## 5. Edge cases and how they are handled

### Cache

| Situation | What happens |
|---|---|
| Same URL, GET vs GET-asking-for-HTML | Two separate cache files (the `Accept` header is in the key). |
| POST body keys in a different order | Same file (keys are sorted before hashing). |
| Redirect | Followed. The stored `url` is the final URL, the key is the requested URL. |
| 404 | Stored and reused until the TTL expires. |
| 202 Accepted | Stored like a 200 (202 counts as 2xx). A 202 often means "not ready yet", so this is probably unintended. |
| 429 / 503 | Not stored. The whole host is paused (`DomainLimiter.throttled`). With `retry_on_throttle=False` the adapter gets the response at once and can defer the job. |
| `store=False` | Not stored. For a site that shows every job at one address (Tech Mahindra). |
| Server asks to wait > 300 s | Not retried this run. The company is recorded as failed. |
| Expired file with ETag | Conditional request. A 304 resets the file's age and reuses the body. |
| Expired file without ETag | Downloaded again in full, file overwritten. |
| Board changes while Workday is resuming | Cached listing pages discarded, result marked partial. |
| robots.txt forbids a URL | `RobotsDisallowed` is raised before any network call. A cached copy is still served if fresh (the cache is checked first). |

### Jobs and storage

| Situation | What happens |
|---|---|
| Same `job_id` twice in one company's results | Second copy ignored, counted as `duplicates`. |
| Job missing from this run | Marked closed (`is_active=False`) **only if** the fetch was complete (adapter not `partial`) **and** the company didn't drop below 50% of its previously active jobs (when it had ≥ 10). Otherwise closing is skipped and the reason is recorded. |
| Closed job appears again | `is_active=True`, counted as `reactivated`, and `updated_at` moves so the change feed reports it. A newer posting date in the listing replaces the stored one; `first_seen_at` stays. |
| Listing-only result (no detail fetched) | Existing description and other detail fields are kept. Only `last_seen_at` / `is_active` change, plus a posting date if the stored one was missing. |
| Detail fetched but the source now lacks a description, posted date or closing date | The old stored value is kept (`KEEP_IF_MISSING`). |
| Description truly removed by the source | `description.txt` / `.html` files are deleted only when the row value is empty. |
| `job_id` contains `/`, spaces, unicode | Cleaned folder name plus a hash suffix (§4.1). |
| Attachment download fails | Recorded in the job's `attachments` list with the error. The job itself still saves. |
| Two jobs link the same file | One copy in `data/attachments/`, both jobs link it (§4.5). |
| Workday job already has a description | Detail request skipped (`known_ids`, `scrape.py:100-115`, `workday.py:352`). |
| Workday job older than 7 days (30 after more than 7 days without a successful run; no limit on the first run) | Detail request skipped, except for the 10 newest per run (`workday_catch_up_per_run`). The listing data only is kept. |
| generic_browser job older than `detail_days` (when the config has a listing summary) | Listing-only, no detail request. |

---

## 6. Companies per adapter

From `data/discovery/adapter_coverage.csv` (738 companies) and the `jobs` table.
"OK last run" = companies whose latest run succeeded.

| Adapter | Companies | OK last run | Jobs in DB | Active jobs | Fetches detail pages? | Skips known jobs? |
|---|---|---|---|---|---|---|
| (no adapter yet) | 205 | – | – | – | – | – |
| workday | 72 | 40 | 6,216 | 5,510 | Yes | **Yes** (+ 7-day window) |
| custom_json | 64 | 56 | 7,782 | 6,494 | Yes (if configured) | No |
| html_cards | 58 | 56 | 2,803 | 2,459 | Yes (if configured) | No |
| generic_browser | 48 | 21 | 4,959 | 4,588 | Yes | Only by date window |
| greenhouse | 43 | 41 | 9,114 | 7,844 | No (listing has everything) | – |
| keka | 40 | 38 | 998 | 940 | No | – |
| darwinbox | 37 | 0 | 0 | 0 | Yes | No |
| zoho_recruit | 23 | 23 | 679 | 630 | Yes | No |
| lever | 18 | 18 | 701 | 609 | No | – |
| oracle_hcm | 18 | 17 | 5,360 | 4,295 | Yes | No |
| successfactors | 16 | 14 | 10,829 | 7,317 | Yes | No |
| phenom | 13 | 11 | 4,731 | 3,357 | Yes | No |
| workable | 11 | 11 | 708 | 651 | Yes | No |
| smartrecruiters | 11 | 11 | 2,424 | 2,188 | Yes | No |
| ashby | 10 | 10 | 287 | 260 | No | – |
| kula | 8 | 8 | 311 | 278 | No | – |
| eightfold | 6 | 6 | 1,782 | 1,279 | Yes | No |
| ripplehire | 6 | 6 | 2,689 | 2,288 | Yes | No |
| freshteam | 6 | 6 | 111 | 111 | No | – |
| recruiterbox | 5 | 5 | 217 | 201 | No | – |
| zwayam | 5 | 4 | 676 | 572 | No | – |
| jazzhr | 3 | 3 | 70 | 67 | No | – |
| peoplestrong | 3 | 3 | 27 | 26 | Yes | No |
| klimb | 3 | 3 | 500 | 452 | No | – |
| pyjamahr | 3 | 3 | 126 | 71 | Yes | No |
| recruiterflow | 1 | 1 | 6 | 6 | No | – |
| html_table | 1 | 1 | 17 | 11 | No | – |
| gem | 1 | 1 | 5 | 5 | No | – |

## 7. Skipping detail pages for known jobs

**Status (2026-12-10, branch `skip-known-job-details`): implemented for all 15 adapters.**

Before every company, `scrape._incremental_hints()` loads the jobs already stored **with a
description** for that company, as `known_ids` (job ids) and `known_urls` (source URL → job
id). When an adapter meets one of those jobs in the listing, it does not request the detail page.
It returns the job through `adapters.base.known_job()`, which builds a `RawJob` with
`listing_only=True` and the same `job_id`. Storage then marks the job as seen again and keeps
every stored detail field. Descriptions are therefore fetched once per job and never refreshed.
Detecting new, closed and reactivated jobs depends only on job ids from the listing, so it is
unchanged. Tests: `backend/tests/test_skip_known.py` replays each adapter's recorded site twice
and checks that run 2 makes no detail request for known jobs, finds nothing new and closes
nothing.

Behaviour changes worth knowing:

* SmartRecruiters no longer stops at the first 429. It still returns every known job (no request
  needed) and only drops unknown ones, so the run stays partial and nothing is closed.
* SuccessFactors: a known job bypasses the job-page country filter. If a country is later removed
  from `scrape.countries`, its already-stored jobs keep appearing until they close.
* generic_browser: a known job (matched by URL) also skips its attachment downloads.

### 7.1 Is the job ID known before the detail page is fetched?

This decides whether an adapter can use Workday's rule: "skip the detail request if the database
already holds a description for this job ID". For that to work, the adapter must be able to work
out the **final** `job_id` (the one `normalize()` will store) from the listing alone. Checked
on 2026-12-10 by reading each adapter and its configs.

| Adapter | ID used for the skip check | Known before detail? | Change needed for a shared skip |
|---|---|---|---|
| workday | `_req_id(listing)` (bulletFields / URL tail) | Yes (already used) | `source_id` prefers the detail's `jobReqId`; the two agree by design but are not compared |
| phenom | listing `jobId` | Yes | None beyond the shared check |
| eightfold | listing position `id` | Yes | None |
| oracle_hcm | listing `Id` | Yes | None |
| darwinbox | listing `id` | Yes | None |
| workable | listing `shortcode` | Yes | None |
| zoho_recruit | listing record `id` | Yes | Already skips the detail when the listing has `Job_Description` |
| peoplestrong | listing `jobCode` | Yes | None |
| ripplehire | listing `jobSeq` / `jobId` | Yes | None |
| pyjamahr | listing `id` | Yes | None |
| smartrecruiters | listing link's job id, else the link | Yes | It puts the **detail** JSON-LD into `listing`, so a skipped job must be emitted as `listing_only` with an empty listing, and it must not count as a failed fetch (today `len(out) != len(links)` marks the run partial) |
| successfactors | trailing number in the job URL, else the URL | Yes | Sitemap mode drops rows whose detail failed (`continue`), and the country filter reads the detail. A skipped known job must bypass both |
| custom_json | config `fields.job_id` (with `job_id_regex`) | Yes. All 3 configs that fetch details (`medibuddy`, `securonix`, `makemytrip-…`) take the ID from the listing | Skip inside `_details()` per item |
| html_cards | card `job_id`, else `fallback_job_id(company, card source_url)` | Yes. 12 detail configs have a card ID; 11 have none but their hash uses the card's URL, which is known before the detail. No config reads `job_id` from the detail page | Compute the same fallback hash before fetching |
| generic_browser | **No.** 94% of its stored IDs (4,678 of 4,959) are the schema.org `identifier` read from the detail page | **No** | See below |

**generic_browser needs a URL-based skip.** Measured on its 4,959 stored jobs:

* Every row has a `source_url`, and no two rows of one company share one, so
  (`company_name`, `source_url`) identifies a job.
* 2,867 URLs carry query strings, but they are content (`jbID`, `JBTITLE`, `funcCode`, `id`,
  `job_code`), not session tokens. Only 2 have `utm_` tracking parameters. A job whose title
  changes gets a new URL (`JBTITLE`), so it is treated as new and its detail fetched once.
  That costs one request and loses nothing.
* **Trap:** a skipped job must keep its stored `job_id`. `normalize()` falls back to a URL number
  or a URL hash when the page's `identifier` is missing. A plain listing-only `RawJob` would
  therefore produce a *different* ID, so storage would record a "new" job and close the old one.
  The skip must pass the stored ID through, for example as `listing={"identifier": stored_id}`,
  which is how the existing `listing_only_links` path (Internshala) already works.

Adapters marked "No" for detail pages get the description in the listing response itself, so
they make one or a few requests per company and the cache barely matters for them. The
detail-fetching adapters with no known-job skip cover about 40,000 jobs. They download most
detail pages again every time the 72-hour TTL runs out.
