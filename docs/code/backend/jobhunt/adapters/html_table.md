# `backend/jobhunt/adapters/html_table.py`

**Source:** [html_table.py](../../../../../backend/jobhunt/adapters/html_table.py)
**In one sentence:** A config-driven adapter for careers pages that are just one server-rendered HTML table, reading each field from the column with a named header.

## What it does

A few careers pages show openings only as a `<table>` with no per-job pages. A YAML file `adapters/custom_configs/{slug}.yaml` with `type: table` names the page, the table's CSS selector, and which header text holds each field. The adapter fetches the page, finds the header row, and maps each data row's cells to fields.

If any configured header is missing, the run fails instead of reading the wrong column (the layout changed). Only what the table shows is stored: there is no description and no dates unless the table has such columns (the code maps only the fields listed below).

## Where it fits

- Picked by [registry.py](registry.md) when a `type: table` config exists. `priority = 5`.
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md).
- Uses `load_config` from [custom_json.py](custom_json.md), `PoliteClient.get_html` ([crawl/polite.py](../crawl/polite.md)), [base.py](base.md) parsers.

## Functions and classes

### `_cell_text(node)`
Cell text with whitespace collapsed.

### `class HtmlTableAdapter`
`name = "html_table"`, `priority = 5`; sets `last_note`.

#### `async fetch_jobs(company, client) -> list[RawJob]`
1. GET `list_url` (non-200 -> `AdapterError`), find `table` (missing -> `AdapterError`).
2. Headers: `thead th` texts, else the first row's `th, td`.
3. For each configured column (and `apply_link_column`), find the header's index; a missing header -> `AdapterError`.
4. Rows: `tbody tr`, else every row after the first. Rows with fewer cells than headers are skipped (spacer or "no openings" rows).
5. Each row becomes a dict of field -> cell text; `apply_url` = the absolute `href` of the first link in the apply column.
6. `source_id` = `job_id` cell; `source_url` = `list_url` (there are no job pages).

#### `normalize(raw, company) -> Job`
Location: `location_strip` regex removed before parsing, raw text kept. Experience: parsed as a range, raw kept otherwise. `job_id` falls back to a hash of company + title.

## Config reference (`type: table`)

| Key | Required | Meaning |
|---|---|---|
| `type` | yes | `table` |
| `list_url` | yes | the page |
| `table` | yes | CSS selector of the `<table>` |
| `columns` | yes | field -> exact header text. Used fields: `job_id`, `role_title`, `department`, `location`, `experience`, `employment_type` |
| `apply_link_column` | no | header of the column whose link is the apply URL |
| `location_strip` | no | regex removed from the location before parsing (e.g. office codes `(CHN_001)`) |
| `source_platform` | no | label, default `"Own site (HTML table)"` |

### Example

```yaml
type: table
list_url: https://example.com/careers/openings
table: table#openings
columns:
  job_id: Job ID
  role_title: Designation
  department: Department
  experience: Experience
  location: Location
apply_link_column: Action
location_strip: '\s*\([A-Z0-9_]+\)$'
```

## Data in and out

| Job field | Source |
|---|---|
| `job_id` | `job_id` column, else hash of company + title |
| `role_title`, `department`, `employment_type` | their columns |
| location | `location` column (stripped for parsing, raw kept) |
| experience | `experience` column |
| `apply_url` | link in `apply_link_column` |
| `source_url` | `list_url` |

Left null: dates, description, salary, `team`.

## Gotchas and limits

- One page only; no paging.
- Two jobs with the same title and no `job_id` column get the same fallback id.
