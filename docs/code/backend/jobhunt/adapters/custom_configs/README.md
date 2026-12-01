# `backend/jobhunt/adapters/custom_configs/`

**Source:** [README_configs.md](../../../../../../backend/jobhunt/adapters/custom_configs/README_configs.md) and the `*.yaml` files in [custom_configs/](../../../../../../backend/jobhunt/adapters/custom_configs/)
**In one sentence:** One YAML file per company whose jobs are not on a supported ATS, telling a generic adapter exactly where on that company's own site (or private API) each job field comes from.

## What it does

About 30 adapters handle known ATS platforms (applicant tracking systems such as Greenhouse or Keka). Many companies, though, publish jobs on their own website or through a small in-house API. Rather than write a new Python adapter for each one, the project has four generic adapters that are driven by a per-company config file in this folder, named `{company_slug}.yaml`.

The `type:` key at the top of each file says which adapter reads it:

| `type:` | Read by | For |
|---|---|---|
| `json` | [custom_json.py](../custom_json.md) | a JSON API (or JSON embedded in the page) |
| `cards` | [html_cards.py](../html_cards.md) | a server-rendered page listing jobs as HTML "cards" |
| `table` | [html_table.py](../html_table.md) | a page that is only an HTML table of openings |
| `browser` | [generic_browser.py](../generic_browser.md) | job links found on a page (optionally rendered with a real browser), each job page read for schema.org data or CSS selectors |

Each adapter's `can_handle` simply checks that `custom_configs/{slug}.yaml` exists and has its `type`. These adapters have a higher `priority` number than the platform adapters (5, and 10 for `browser`), so a company that also matches a platform adapter is read by the platform adapter (see [registry.py](../registry.md)).

The guiding rule matches the rest of the code: **mapping is explicit.** A field is filled only if the config names where it comes from; dates are parsed only in the format the config declares; anything else stays null.

## Where it fits

- Read by the four adapters above through `load_config(slug, kind)` in [custom_json.py](../custom_json.md).
- Drafted in part by [gen_browser_configs.py](../gen_browser_configs.md) (`type: browser` files with `auto_generated: true`).
- Usually paired with an [overrides.yaml](../overrides.md) entry that sets `platform: Own site` (or similar) and the `careers_url`.
- The original format reference is `README_configs.md` in the same folder.

## Config format

### `type: json`
- `request`: `{method: GET|POST, url, json | form, headers}`. The URL may contain `{page}`, `{offset}` and values from `prefetch`.
- `embedded`: instead of `request`, read JSON embedded in an HTML page (`url`, a text `marker` before the JSON, optional `next_rsc: true` for Next.js data, `unescape: angular_state` for Angular's escaped state).
- `prefetch`: optional; fetch a page first and capture a value with a regex (e.g. a nonce) for use in the request.
- `pagination`: optional `{kind: page|offset, start, size, total_path}`. No page cap beyond a 1000-page safety guard.
- `detail`: optional per-job request; its keys are mapped as `_detail.<key>`.
- `items_path`: dotted path to the job list (`$` = top level; `[0]` and `[*]` supported). `items_are_dict_values: true` when the jobs are grouped as `{group: [jobs]}`.
- `fields`: target `Job` field → dotted path in each item. Supported targets include `job_id`, `role_title`, `department`, `team`, `location` (or a list of paths joined with ", "), `city`, `state`, `country`, `workplace_type`, `employment_type`, `experience` or `experience_min` + `experience_max` or `experience_in_text`, `salary_raw`, `posted_date`, `closing_date`, `description_html` (one path or a list joined in order) or `description_text`, `apply_url`, `source_url`.
- `job_id_regex`, `date_formats` (`iso` default, `human`, `epoch_ms`, `epoch_s`), `templates` (build URLs from item fields), `base_url`, `default_country` (only together with `default_country_reason`).
- Rules: `posted_date` only from a field meaning posted/published (not created/updated); a bare number for experience is stored raw only.

### `type: table`
- `list_url`, `table` (CSS selector of the `<table>`), `columns` (field → exact header text), optional `apply_link_column`, optional `location_strip` regex. A missing header fails the run instead of reading the wrong column.

### `type: cards`
- `list_url`, `card` (CSS selector, one element per job), optional `skip_title_regex`, `fields` (field → CSS selector, or `{css, attr | html: true | own_text: true, regex}`; a list joins several sources), optional `detail` (fetch each job page: `description` selector, `label_css` + `labels` to read the value next to a label such as "Experience"), `date_formats`, `paging`. Also documented: `parent_text`, `description_all`, `detail.fields`, and `ancestor` + `map` for reading an enclosing element.

### `type: browser`
- Not described in `README_configs.md`; the format is in the docstring of [generic_browser.py](../generic_browser.md): `list_url`, `job_link_regex`, `render_list`, `render_detail`, optional `paging`, optional `selectors` for pages without schema.org JobPosting data.

### Keys used in files but not in the format reference
- `evidence` (free text: why the config is correct), `verified_from` (path of the discovery capture it was built from), `auto_generated`, `notes`: documentation only.
- `source_platform`: read by `custom_json`, `html_cards` and `html_table` to override the stored `source_platform` label (e.g. `BambooHR`, `GoHire`, `Custom (JSON API, MyNextHire)`).
- `group_items_key`: read by `custom_json` for nested groups (one file).

## What is in the folder

99 files at the time of writing, grouped by `type:`:

| `type:` | Files | Examples |
|---|---|---|
| `json` | 40 | `zerodha.yaml` (GET `careers.zerodha.com/api/jobs`), `swiggy.yaml`, `atlassian.yaml`, `securonix.yaml` (BambooHR JSON), `licious.yaml` (MyNextHire) |
| `browser` | 40 (32 marked `auto_generated: true`) | `arm.yaml` (Radancy/TalentBrew search pages with JSON-LD job pages, hand-written), `google.yaml`, `ecozen.yaml` |
| `cards` | 18 | `doceree.yaml`, `shiprocket.yaml`, `piersight.yaml` (GoHire board) |
| `table` | 1 | `data-patterns.yaml` (Data Patterns' current-openings table) |

## Gotchas and limits

- File names must equal the company's `slug`; a mismatch means the config is never found.
- A config for a company that also matches a platform adapter is ignored for that company (lower priority). For example `innovaccer.yaml` is `type: browser`, while [overrides.yaml](../overrides.md) points Innovaccer at Workable, so the Workable adapter is used.
- `optum-unitedhealth-group.yaml` contains `paging.max_pages: 30` and `max_jobs: 400`; no adapter code reads either key, so they have no effect.
- Auto-generated `browser` configs are heuristic drafts and should be reviewed before being trusted.
