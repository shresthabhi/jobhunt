# `backend/jobhunt/adapters/html_cards.py`

**Source:** [html_cards.py](../../../../../backend/jobhunt/adapters/html_cards.py)
**In one sentence:** A config-driven adapter for careers pages that list each job as an HTML "card", reading every field from a CSS selector named in a per-company YAML file.

## What it does

Some company careers pages are plain server-rendered HTML where each job is a box ("card") holding a title, location, maybe a link. A YAML file `adapters/custom_configs/{slug}.yaml` with `type: cards` names the CSS selector for one card (CSS selectors are the patterns web pages use to pick elements, like `div.job` or `h5.title`), and for each field, where inside the card it is: the text of an element, its inner HTML, an attribute, optionally narrowed by a regex, optionally translated with a lookup map.

The adapter fetches the list page (and optionally more list pages), turns each card into a row, skips cards with no title or a title matching `skip_title_regex`, and merges duplicates. If `detail` is configured, it fetches each job's own page and reads the description and any *labelled* values ("Experience range" -> the element right after that label).

Nothing is read by position and nothing is guessed: a field the config does not name stays null, and a relative date like "3 months ago" is kept as raw text only.

## Where it fits

- Picked by [registry.py](registry.md) when a `type: cards` config exists. `priority = 5` (after platform adapters).
- Called by [scrape.py](../scrape.md); stored by [storage.py](../storage.md). Sets `partial` when a later list page fails.
- Uses `load_config` from [custom_json.py](custom_json.md), `PoliteClient.get_html` ([crawl/polite.py](../crawl/polite.md)), `progress.stage`, [base.py](base.md) parsers.
- Config format is also summarised in [README_configs.md](../../../../../backend/jobhunt/adapters/custom_configs/README_configs.md).

## Functions and classes

### `_TEXT_FIELDS`
Fields whose values are HTML-unescaped and whitespace-collapsed in `normalize`: `job_id`, `role_title`, `department`, `location`, `workplace_type`, `employment_type`, `experience`, `posted_date`.

### `_norm(s)`
Collapses whitespace.

### `_pick(card, spec, base) -> str | None`
Reads one value from a card (or page) according to a "spec":
- a string: shorthand for `{css: "<string>"}`;
- a list of specs: each read and joined with newlines (e.g. description sections);
- a dict with:
  - `css`: selector inside the card (omitted = the card itself), or
  - `ancestor`: selector of an enclosing element (walks up from the card, e.g. the department tab a card sits in);
  - `parent_text: true`: use the matched element's parent (text next to an icon);
  - then one of `attr` (an attribute; `href`/`src` are made absolute), `html: true` (inner HTML), `own_text: true` (only the element's own text, without child badges like "New"), or default (all text);
  - `regex`: keep group 1 of the first match (no match -> null);
  - `map`: translate the value with a lookup table; values not in the table become null.

### `_labelled(tree, label_css, label) -> str | None`
Finds the first element matching `label_css` whose whole text equals `label`, then returns the text of the next non-blank sibling.

### `PAGE_GUARD = 1000`
Highest list page number (a guard against endless paging, not a job cap).

### `class HtmlCardsAdapter`
`name = "html_cards"`, `priority = 5`. Run attributes: `last_note`, `partial`.

#### `can_handle(company)`
A `type: cards` config exists.

#### `async fetch_jobs(company, client) -> list[RawJob]`
1. GET `list_url` (non-200 -> `AdapterError`); parse cards with `add_cards`.
2. `add_cards`: for each element matching `card`, read every configured field; skip if no `role_title` or it matches `skip_title_regex` (case-insensitive). De-duplicate by `job_id`, else `source_url`, else the whole row (so the same title in two cities stays two jobs).
3. If `paging.url` is set and the first page had jobs: GET pages `start` (default 2) up to 1000, with `{page}` and `{offset}` = `(page - 1) * size`; stop at the first page that adds no new jobs. A non-200 page stops paging and sets `partial = True`.
4. No rows and `min_jobs > 0` -> `AdapterError`. (With `min_jobs` unset, an empty result is returned without error.)
5. `detail` (optional), for each row with a `source_url` (GET with `detail=True`; failures skipped):
   - `when`: optional; only cards whose `field` matches `regex` get their page opened (Canara HSBC Life: the list marks cut-off text with "...");
   - `remove`: optional; elements left out of the page before it is read; `remove_repeats` does so only when their text is on the page twice;
   - `description`: inner HTML of the first match, or of every match joined when `description_all: true`, stored as `_description_html`;
   - `link`: optional; the card's link to its job page when it changes on every load. It opens the page but is not stored and plays no part in the job's id;
   - `fields`: more specs read from the page body, then from the whole page; only fill fields still empty;
   - `labels`: field -> label text, read with `_labelled` using `label_css` (default `*`); only fill empty fields.
6. `RawJob`: `source_id` = `job_id`, `source_url` = row `source_url` or `list_url`, `listing` = the row.

#### `normalize(raw, company) -> Job`
See mapping.

## Config reference (`type: cards`)

| Key | Required | Meaning |
|---|---|---|
| `type` | yes | `cards` |
| `list_url` | yes | page that lists the jobs |
| `card` | yes | CSS selector matching one element per job |
| `fields` | yes | field -> spec (see `_pick`). Fields used by `normalize`: `job_id`, `role_title` (required per card), `department`, `location`, `workplace_type`, `employment_type`, `experience`, `posted_date`, `description_html`, `apply_url`, `source_url` |
| `skip_title_regex` | no | cards whose title matches are not jobs (e.g. "Open Applications") |
| `paging` | no | `{url, start (default 2), size}`; `{page}` / `{offset}` placeholders |
| `detail` | no | `{description, description_all, fields, labels, label_css}` read from each job's `source_url` |
| `date_formats` | no | `{posted_date: human/iso}`; omitted = date kept raw only |
| `default_country` | no | used when no country is found, only together with `default_country_reason` |
| `default_country_reason` | with the above | why the default is safe |
| `min_jobs` | no | if > 0, finding no cards is an error |
| `source_platform` | no | label, default `"Own site (HTML cards)"` |

`evidence` is documentation only.

### Example

```yaml
type: cards
list_url: https://example.com/careers
card: section#jobs div.job
skip_title_regex: ^open applications?$
fields:
  job_id: {attr: data-job-id}
  role_title: {css: h5, own_text: true}
  location: {css: "img[alt=Location]", parent_text: true}
  department: {ancestor: div.tab-pane, attr: id, map: {eng: Engineering, ops: Operations}}
  source_url: {css: "a[href]", attr: href}
detail:
  description: .jobContent
  label_css: small
  labels: {experience: Experience range, posted_date: Job posted on}
date_formats: {posted_date: human}
paging: {url: "https://example.com/careers?page={page}", start: 2}
min_jobs: 1
```

## Data in and out

| Job field | Source |
|---|---|
| `job_id` | `job_id`, else a hash of company + `source_url` (or of title + location when the job has no URL of its own) |
| `role_title`, `department` | as mapped |
| `posted_date` | parsed only when `date_formats.posted_date` is `human`, `iso` or `dmy` (`25-12-2026`); raw text always kept |
| location | `location` parsed; `workplace_type` normalised; optional default country |
| experience | `experience` text parsed as a range; raw kept if not parseable |
| `description_html` | detail `_description_html`, else mapped `description_html` |
| `apply_url` | `apply_url`, else `source_url` |
| `source_url` | the job's own link, else `list_url` |

Left null: `team`, `closing_date`, salary.

## Gotchas and limits

- Without `min_jobs`, a broken `card` selector returns zero jobs as a successful run (see report).
- Dates like `10/11/2025` are never parsed here unless declared `dmy`.
- A job without its own URL gets an id from title + location; renaming the job creates a "new" job.
