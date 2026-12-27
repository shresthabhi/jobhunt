# `backend/jobhunt/adapters/custom_json.py`

**Source:** [custom_json.py](../../../../../backend/jobhunt/adapters/custom_json.py)
**In one sentence:** A configurable adapter for companies that publish jobs through their own JSON API (or embed JSON in a page), driven entirely by a per-company YAML file.

## What it does

Many companies do not use a known ATS (applicant tracking system: the software companies use to post jobs) but still have a JSON API behind their careers page. Instead of writing a new adapter for each, this module reads a small YAML file, `adapters/custom_configs/{company slug}.yaml` with `type: json`, that says where to request the jobs, how to page, where the list of jobs sits in the response, and which key in each job holds which field.

Mapping is explicit: a `Job` field is filled only if the config names its source, and dates are parsed only in the format the config declares. Nothing is guessed. The same file also provides two helpers (`load_config`, `get_path`) that the other config-driven adapters ([html_cards.py](html_cards.md), [html_table.py](html_table.md), [generic_browser.py](generic_browser.md)) reuse.

There are two ways to get the data:
- **API mode** (`request:`): call the API, optionally after scraping a token from a page (`prefetch:`), page through results (`pagination:`), and optionally call a per-job detail URL (`detail:`).
- **Embedded mode** (`embedded:`): the jobs are JSON inside a server-rendered page (after a marker string), sometimes in Angular's escaped state or Next.js streaming chunks.

## Where it fits

- Picked by [registry.py](registry.md) when `custom_configs/{slug}.yaml` exists and has `type: json`. `priority = 5`, so platform adapters (priority 0) are tried first.
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md). Sets `partial` so storage does not close jobs after an incomplete paging run.
- Uses `PoliteClient` ([crawl/polite.py](../crawl/polite.md)): `get`, `post`, `request(form=...)`, `get_html`. Uses [base.py](base.md) parsers.
- Config file format is also summarised in [README_configs.md](../../../../../backend/jobhunt/adapters/custom_configs/README_configs.md).

## Functions and classes

### Constants
- `CONFIG_DIR`: `adapters/custom_configs/`.
- `PAGE_GUARD = 1000`: maximum list requests in one run (a guard against endless paging, not a job cap).
- `_PLACEHOLDERS`: description values treated as empty: NA, N/A, N.A., -, --, TBD, NULL, NONE.

### `load_config(slug, kind) -> dict | None`
Reads `{slug}.yaml` and returns it only if its `type` equals `kind` (`json`, `browser`, `cards`, `table`). Shared by the other config-driven adapters.

### `get_path(obj, path) -> Any`
Reads a value by a dotted path: `a.b.c`, list index `[0]`, and `[*]` (every element of a list). With `[*]` the result is a list (empties removed) or `None`; otherwise the single value or `None`. Example: `locations[*].city`.

### `as_text(v) -> str | None`
Turns any value into text: lists are joined with "; " (de-duplicated); dicts use the first present key of `rendered`, `name`, `label`, `valueLabel`, `title`, `value`, `city`.

### `parse_with(fmt, value) -> date | None`
`epoch_ms`, `epoch_s`, `human` ("5 Nov 2026", "Nov 5, 2026"), anything else = ISO.

### `_fill(template, values)`
Replaces `{name}` placeholders in strings (recursively in dicts/lists). Unknown placeholders are left as they are.

### `class CustomJsonAdapter`
`name = "custom_json"`, `priority = 5`. Run attributes: `last_note`, `partial`, `detail_failed`.

#### `can_handle(company)`
A `type: json` config exists for `company.slug`.

#### `async _request(client, req, values)`
Sends the configured request with placeholders filled: GET; POST with a JSON body (`json:`); or POST form-encoded (`form:`, the default for POST without `json`). Optional `headers`.

#### `async _embedded(client, emb)`
GETs `emb.url` as HTML; applies `unescape: angular_state` (`&q;` -> `"`, `&s;` -> `'`, `&l;` -> `<`, `&g;` -> `>`, `&a;` -> `&`) and/or `next_rsc: true` (decode and join every `self.__next_f.push([1,"..."])` chunk); finds `marker`; decodes the JSON value right after it. Errors -> `AdapterError`.

#### `async _details(client, det, items, skip, posted)`
For each item, fills `{dotted.path}` placeholders in `det.url` from the item (URL-encoded), GETs it (`detail=True`) and stores the response (or its `item_path` part) on the item as `_detail`. Fields can then map `_detail.<key>`. Missing placeholder values or failed requests are counted in `detail_failed`; the item is kept without `_detail`. With `det.css` the page is read as HTML: `_detail.<name>` is the inner HTML of every match of that selector, and an HTTP 429/503 or bot check leaves the remaining pages for the next run. Items are asked for newest first when the list gives a posting date (`posted`), so the jobs left out are the oldest.

#### `async fetch_jobs(company, client) -> list[RawJob]`
- **Embedded mode:** read the embedded value, take `items_path` (or the value itself when `items_path` is `$`), require a list, set `source_id` from `fields.job_id`. `partial = False`. (Detail requests and `job_id_regex` are not applied in this mode.)
- **API mode:**
  1. `prefetch` (optional): GET a page, take group 1 of `regex`, store it as placeholder `{name}`.
  2. Loop over pages (once if no `pagination.kind`; up to 1000 otherwise). Each iteration sets placeholders `{page}` = `start + i` and `{offset}` = `start + i * size`, sends the request (non-200 or non-JSON -> `AdapterError`), extracts `items_path`, optionally flattens grouped dicts (`items_are_dict_values`, `group_items_key`), and appends.
  3. Stop (and clear `partial`) when not paginated, a page is empty, a page is shorter than `size`, or the count reaches `total_path`. If the 1000-request guard is reached instead, `partial` stays `True`.
  4. `detail` requests, if configured.
  5. `source_id` from `fields.job_id`, narrowed by `job_id_regex` (group 1) if set.
- `last_note`: item count, API total, failed details.

#### `normalize(raw, company) -> Job`
Maps fields as described in the config reference below, then:
- `description_html` is kept only if it contains `<`; placeholders like "N/A" count as empty. `description_text` is the mapped text field, else the HTML converted to text.
- Location: `location` (one path or a list joined with ", "), `workplace_type` normalised; `country`/`city`/`state` fill whatever parsing did not; `default_country` applies only when `default_country_reason` is also present.
- Experience: `experience_min`/`experience_max` (structured) win; else `experience` text (a bare number is kept raw only, since "3" could mean minimum or exact); else `experience_in_text` (only an explicit "N-M years ... experience" phrase).
- Salary: `salary_raw` parsed only with a currency or LPA marker.
- URLs: `templates.<field>` if configured, else the mapped value joined to `base_url` (default `careers_url`). `source_url` falls back to `careers_url`.
- `job_id`: `source_id`, else a hash of company name + `source_url` (or the title when no URL is mapped).
- `source_platform`: config value, default `"Custom (JSON API)"`.

## Config reference (`type: json`)

| Key | Required | Meaning |
|---|---|---|
| `type` | yes | `json` |
| `request` | API mode | `{method: GET/POST, url, json?, form?, headers?}`; `url`/`json`/`form` may use `{page}`, `{offset}` and the prefetch name |
| `embedded` | embedded mode | `{url, marker, unescape?: angular_state, next_rsc?: true}` |
| `prefetch` | no | `{url, regex, name}`: group 1 of `regex` on that page becomes `{name}` |
| `pagination` | no | `{kind, start, size, total_path}`. Any non-empty `kind` turns paging on; `kind: page` makes `start` default to 1 (else 0). `size` is used for `{offset}` and to detect the last (short) page. `total_path` is a path to the total count in the response. |
| `items_path` | yes | path to the job list; `$` = the response itself |
| `items_are_dict_values` | no | the list is a dict of groups (`{"Sales": [...]}`); flatten its values |
| `group_items_key` | no | with the above: each group is a dict whose `key` holds the list (`{"Sales": {"jobs": [...]}}`) |
| `detail` | no (API mode) | `{url, item_path?}` or, for HTML job pages, `{url, css: {name: selector}}`; `url` uses `{dotted.path}` placeholders from each item; or `{url, json_css, item_path}` for a page that carries its data as JSON in an element; map fields as `_detail.<key>` |
| `fields` | yes | Job field -> path in each item. Supported: `job_id`, `role_title`, `department`, `team`, `location` (path or list), `city`, `state`, `country`, `workplace_type`, `employment_type`, `experience` / `experience_min` + `experience_max` / `experience_in_text`, `salary_raw`, `posted_date`, `closing_date`, `description_html` (path or list), `description_text`, `apply_url`, `source_url` |
| `job_id_regex` | no | group 1 of this regex on the `job_id` value becomes the id (API mode only) |
| `date_formats` | no | `{posted_date: iso/human/epoch_ms/epoch_s, closing_date: ...}`; default iso |
| `fields.source_updated_date` | no | for a source whose posting date moves with every edit (Accenture): [storage.py](../storage.md) keeps the first date while the job is open and records the edit |
| `minimum_timeout_seconds` | no | lower bound for the company's time limit, within the scrape ceiling |
| `templates` | no | `{source_url: "https://x.com/jobs/{id}", apply_url: ...}`; placeholders are item paths; any missing value -> null |
| `experience_unit` | no | `months`: `experience_min` / `experience_max` are divided by 12 |
| `experience_zero_is_blank` | no | 0-0 means experience isn't stated |
| `base_url` | no | joins relative URLs (default: company `careers_url`) |
| `default_country` | no | used when no country is found, and only if `default_country_reason` is also set |
| `default_country_reason` | with the above | why the default is safe (documentation and a safety switch) |
| `source_platform` | no | label stored in `jobs.source_platform` |

Keys such as `evidence`, `verified_from` and `notes` appear in real configs as documentation; the code does not read them. A `pagination.max_pages` key in some configs is also not read (paging has no cap besides the 1000-request guard).

### Example

```yaml
type: json
request:
  url: https://careers.example.com/api/jobs?country=IN&offset={offset}&limit=100
  method: GET
pagination: {kind: offset, start: 0, size: 100, total_path: meta.total}
items_path: data.jobs
base_url: https://careers.example.com
fields:
  job_id: id
  role_title: title
  department: team.name
  location: [office.city, office.state]
  posted_date: publishedAt
  description_html: body
  source_url: path
date_formats: {posted_date: iso}
source_platform: Own site (JSON API)
```

## Data in and out

- Network: whatever the config names (API URLs, an optional prefetch page, an optional per-job detail URL, or one HTML page in embedded mode).
- Files read: `backend/jobhunt/adapters/custom_configs/{slug}.yaml` (in both `fetch_jobs` and `normalize`).
- `RawJob.source_url` is always `None` here; the URL is computed in `normalize`.
- Left null unless mapped: every field. `attachments` is never set by this adapter.

## Gotchas and limits

- In embedded mode, `detail` and `job_id_regex` are ignored (see report).
- A non-200 on any list page fails the whole company (no partial result is kept).
- Because `{offset}` is `start + i * size`, page-style APIs that start at 1 also get `{offset}` values 1, 101, ...; use `{page}` for those.
