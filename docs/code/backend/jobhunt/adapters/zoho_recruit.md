# `backend/jobhunt/adapters/zoho_recruit.py`

**Source:** [zoho_recruit.py](../../../../../backend/jobhunt/adapters/zoho_recruit.py)
**In one sentence:** Reads jobs from Zoho Recruit career portals using only the server-rendered HTML pages, which embed the job data as JSON.

## What it does

Zoho Recruit is an ATS (applicant tracking system: the software companies use to post jobs). Each company's portal lives at a host like `skyroot.zohorecruit.in`. Its robots.txt allows only a few public paths (`/jobs/*`, `/careers`, ...) and forbids the JSON API the page itself calls. So this adapter reads the HTML instead:

- The list page `https://{host}/jobs/{portal}` contains a hidden `<input id="jobs" value="[...]">` holding every opening as HTML-escaped JSON.
- A job page `https://{host}/jobs/{portal}/{id}` contains `var jobs = JSON.parse('[...]')` with one record that has more fields.

Which fields a portal shows is configured by the company. The list often lacks `Job_Description` and `Date_Opened`, so the job page is fetched only when the list record has no `Job_Description` key. There is no server-side country filter.

## Where it fits

- Picked by [registry.py](registry.md) when `platform == "Zoho Recruit"` and `board_token` (the host) is set.
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md).
- Uses [base.py](base.md) parsers and `PoliteClient.get_html` ([crawl/polite.py](../crawl/polite.md)).

## Functions and classes

### Regexes
`_LIST_INPUT` (the hidden input), `_DETAIL_VAR` (the `JSON.parse('...')` string), `_JS_ESC` / `_JS_SIMPLE` (JavaScript escape sequences), `_ISO_DAY` (`yyyy-mm-dd`).

### `_js_unescape(s) -> str`
Decodes JavaScript string escapes (`\xNN`, `\uNNNN`, `\n`, `\'`, ...).

### `_list_records(page) -> list | None`
Finds the hidden input, HTML-unescapes its value and parses it as JSON. Raises `json.JSONDecodeError` on bad JSON (turned into `AdapterError` by the caller).

### `_detail_record(page) -> dict | None`
Finds the `var jobs = JSON.parse('...')` string, JS-unescapes and parses it; returns the first record.

### `_portal(company, host) -> str`
Portal name from a known URL on the same host (`/jobs/{portal}` or `?pagename=`), else Zoho's default `"Careers"`.

### `_experience(value) -> (raw, min, max)`
Parses the short `Work_Experience` picklist: "1-3 years", "5+ years" / "1+", "8 years" (min only), "Fresher" (0-0). Other text stays raw only.

### `class ZohoRecruitAdapter`
`name = "zoho_recruit"`; sets `last_note`.

#### `async fetch_jobs(company, client) -> list[RawJob]`
Normalises the token to a bare host, fetches the list page (non-200 -> `AdapterError`; no embedded list -> `AdapterError`), then for each record with an `id`: fetch the job page (`detail=True`) only if `Job_Description` is missing. `last_note` counts jobs and detail pages fetched.

#### `normalize(raw, company) -> Job`
Merges list and detail records (detail wins) and maps fields; only string/number values are used.

## Data in and out

| Job field | Source |
|---|---|
| `job_id` | `id` |
| `role_title` | `Posting_Title`, else `Job_Opening_Name` |
| `department` | `Client_Name.name` (Zoho labels this "Department Name" in its layouts) |
| `posted_date` / `_raw` | `Date_Opened`, parsed only if exactly `yyyy-mm-dd` |
| `location_raw` | `City, State, Country` joined |
| city/state/country | the structured `City`/`State`/`Country` fields win over parsing |
| `workplace_type` | remote if `Remote_Job` (or `Remote_Option`) is `true`, else from location text |
| `employment_type` | `Job_Type` |
| experience | `_experience(Work_Experience)`; else numeric `Experience` (min) / `Maximum_Experience` (max) |
| salary | `Salary` text; if it has no currency, retried with the record's `Currency` prefixed (raw kept as shown) |
| `description_html` | `Job_Description` |
| `source_url`, `apply_url` | `https://{host}/jobs/{portal}/{id}` |

Left null: `team`, `closing_date`.

## Gotchas and limits

- Everything comes from one list page; there is no paging.
- The JSON API is never called, by design (robots.txt).
- Experience strings outside the literal shapes above are stored raw without numbers.
