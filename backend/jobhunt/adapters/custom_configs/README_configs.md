# Per-company adapter configs

`{company_slug}.yaml`, one per company. `type: json` is read by `custom_json.py`; `type: browser`
by `generic_browser.py`; `type: table` by `html_table.py`.

## type: json
```yaml
type: json
request: {method: GET|POST, url: "...{page}...{offset}...", json: {...} | form: {...}, headers: {}}
embedded: {url: page, marker: '"initialJobs":', next_rsc: true}  # instead of request: JSON in the page
prefetch: {url: page, regex: 'const nonce = "(\w+)"', name: nonce}   # optional; fills {nonce}
pagination: {kind: page|offset, start: 1, size: 100, max_pages: 50, total_path: hits}  # optional
items_path: data.jobs          # dotted path; "$" = top-level list; [0] / [*] supported
items_are_dict_values: true    # optional: items_path is {group: [jobs]}
fields:                        # dotted paths into each item; unmapped fields stay null
  job_id, role_title, department, team, location, city, state, country, workplace_type,
  employment_type, experience | experience_min + experience_max | experience_in_text
  (only an explicit "N-M years ... experience" phrase in that text), salary_raw, posted_date,
  closing_date, description_html (one path, or a list joined in order) | description_text,
  apply_url, source_url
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
