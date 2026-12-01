# Per-company adapter configs

`{company_slug}.yaml`, one per company. `type: json` is read by `custom_json.py`; `type: browser`
by `generic_browser.py`; `type: table` by `html_table.py`.

## type: json
```yaml
type: json
request: {method: GET|POST, url: "...{page}...{offset}...", json: {...} | form: {...}, headers: {}}
embedded: {url: page, marker: '"initialJobs":', next_rsc: true}  # instead of request: JSON in the page
                               # (unescape: angular_state for Angular's &q;-escaped serverApp-state)
prefetch: {url: page, regex: 'const nonce = "(\w+)"', name: nonce}   # optional; fills {nonce}
pagination: {kind: page|offset, start: 1, size: 100, total_path: hits}  # optional; no page cap
detail: {url: "https://x.com/api/jobs/{slug}", item_path: data}  # optional per-job request; map its keys as _detail.<key>
items_path: data.jobs          # dotted path; "$" = top-level list; [0] / [*] supported
items_are_dict_values: true    # optional: items_path is {group: [jobs]}
fields:                        # dotted paths into each item; unmapped fields stay null
  job_id, role_title, department, team, location, city, state, country, workplace_type,
  employment_type, experience | experience_min + experience_max | experience_in_text
  (only an explicit "N-M years ... experience" phrase in that text), salary_raw, posted_date,
  closing_date, description_html (one path, or a list joined in order) | description_text,
  apply_url, source_url
  (location may also be a list of paths, joined with ", " in order: [addr.city, addr.state])
job_id_regex: '/(\d+)-'         # optional: group 1 of this regex on the job_id value is the id
date_formats: {posted_date: iso|human|epoch_ms|epoch_s}   # default iso; never guessed
templates: {source_url: "https://x.com/jobs/{id}"}         # build URLs from item fields
base_url: https://x.com        # for relative URLs (default: company careers_url)
default_country: India         # only together with default_country_reason
```
Rules: posted_date only from a field that means posted/published/released (not created/updated);
a bare-number experience value is stored raw only.

## type: table
For a careers page that is only a server-rendered HTML table (no per-job pages we can read).
Columns are matched by their header text; a missing header fails the run instead of guessing.
```yaml
type: table
list_url: https://x.com/careers/openings
table: table#openings          # CSS selector of the <table>
columns:                       # field -> exact header text
  job_id: Job ID
  role_title: Designation
  department: Department
  experience: Experience
  location: Location
apply_link_column: Action      # optional: href of the link in this column is apply_url
location_strip: '\s*\([A-Z0-9_]+\)$'   # optional: regex removed before parsing (raw kept)
```

## type: cards
For a careers page that lists jobs as HTML cards (read by `html_cards.py`). Each field names its
source; nothing is read by position. Optional job-page reads take a description selector and
*labelled* values: the element right after a label element whose whole text matches.
```yaml
type: cards
list_url: https://x.com/careers
card: section#jobs div.job               # one element per job (duplicates by job_id/url are merged)
skip_title_regex: ^open applications?$  # optional: placeholders that aren't jobs
fields:                                  # field -> "css" | {css, attr | html: true | own_text: true, regex}
  job_id: {attr: data-job-id}            #   css omitted = the card itself; own_text skips child badges
  role_title: h5                         #   regex: group 1 of the match is the value
  location: .meta .location small
  source_url: {css: "a[href]", attr: href}
  description_html: [{attr: data-description}, {attr: data-responsibility}]   # list = joined
detail:                                  # optional: fetch each source_url
  description: .jobContent
  label_css: small                       # elements that hold labels
  labels: {department: Department, posted_date: Job posted on}
date_formats: {posted_date: human|iso}   # omitted: kept raw only (e.g. "3 months ago")
paging: {url: "https://x.com/careers?page={page}", start: 2}   # optional: more list pages until
#   one adds no new job ({offset} = (page - 1) * size with `size: N`, e.g. Avature jobOffset)
# also: {css, parent_text: true} reads the text next to an icon (the matched element's parent);
# detail.description_all: true joins every match of detail.description; detail.fields maps
# field -> spec (same forms as `fields`) read from the job page.
# Cards with no job_id/source_url are merged only when every field matches.
# {ancestor: 'div.tab-pane', attr: id, map: {deeplearning: Deep Learning}} reads an enclosing
# element; `map` turns a value into the label the page shows for it (unmapped -> null).
```
