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
#   HTML job page instead of an API: detail: {url: '{url}', css: {description: .job-text}} puts the
#   inner HTML of every match in _detail.description; a url that is only a placeholder is used as is
#   The page carries its data as JSON (Next.js): detail: {url: ..., json_css: script#__NEXT_DATA__,
#   item_path: props.pageProps.job}
experience_unit: months        # optional: experience_min/max are months (Workline)
experience_zero_is_blank: true # optional: the site sends 0-0 when experience isn't stated (Zee)
items_path: data.jobs          # dotted path; "$" = top-level list; [0] / [*] supported
items_are_dict_values: true    # optional: items_path is {group: [jobs]}
items_as_text: true            # optional: the list at items_path is itself JSON text (Workline)
drop_fields: [recruiter]       # optional: item fields (dotted paths) removed before anything is stored
# In a description_html list, an entry with {dotted.path} placeholders is HTML filled with plain
#   text from the item, left out when a value is missing: '<p>Recruiter: {contact.name}</p>'
#   A value that is a list becomes bullets: '<h3>Skills</h3>{job.skills}' (Fynd)
                               # (use it when a feed carries names or emails of staff)
fields:                        # dotted paths into each item; unmapped fields stay null
  job_id, role_title, department, team, location, city, state, country, workplace_type,
  employment_type, experience | experience_min + experience_max | experience_in_text
  (only an explicit "N-M years ... experience" phrase in that text), salary_raw, posted_date,
  source_updated_date (only if the date in posted_date moves when the job is edited),
  closing_date, description_html (one path, or a list joined in order) | description_text,
  apply_url, source_url
  (location may also be a list of paths, joined with ", " in order: [addr.city, addr.state])
job_id_regex: '/(\d+)-'         # optional: group 1 of this regex on the job_id value is the id
date_formats: {posted_date: iso|human|epoch_ms|epoch_s}   # default iso; never guessed
                               #minimum_timeout_seconds: 3600   # optional: a long full-board run, subject to the scrape ceiling
templates: {source_url: "https://x.com/jobs/{id}"}         # build URLs from item fields
base_url: https://x.com        # for relative URLs (default: company careers_url)
default_country: India         # only together with default_country_reason
```
Rules: posted_date only from a field that means posted/published/released (not created/updated);
a bare-number experience value is stored raw only.
For paged embedded data, put `{page}` or `{offset}` in `embedded.url` and set `pagination` as for
an API. Set `total_path` when the source publishes the advertised count. A listing that ends before
that count is marked partial so it cannot close older jobs.
A whole-value placeholder such as `pageNumber: "{page}"` preserves the number in a JSON body.
Use `pagination.count_id_path` when the API totals count unique publication records and several
of those records can share the same requisition ID used to deduplicate jobs.
Use `item_filter` with `path` and `equals` to select an employer's jobs from a shared feed.
Pagination reconciles against the full feed total before applying that filter.
For a listing split into categories, `categories` provides `url`, `selector` and `attribute` for the
public category list. Use `{category}` in `request.url` and map `count_path` and `total_path` to the
per-category and board-wide counts in each response when the site publishes them. Use
`categories.values` when a visible category has a separate name in the feed's URL.
Map a JSON string field with
`{json: field_name, path: '[*].Address'}` to read its decoded data.
`categories.supplement_requests` can supply extra public filters to try when the categories
return fewer unique requisitions than the board total.

Set `partial: true` on a browser or cards config when its public listing only covers part of the
company's board. Such a result can add and update jobs while skipping closure of missing jobs.

For public controls that change pages without a distinct URL, use `paging.next_click` with a CSS
selector for the enabled Next button and `paging.item_selector` for the job links or ID cells
that change when the next page loads. An optional `paging.end_selector` identifies the final
page. The scraper marks results partial if the next page stalls or pagination stops early.
`paging.page_size` can select a value offered by the site's own page-size dropdown before paging.
`paging.page_indicator` can track the selected page in a virtualized list where job rows overlap
during navigation. Use it with a published total to check completeness.
For a published count, set `paging.total` with `css` and an optional `attr` or `regex` capture.
A mismatch leaves the run partial.

**Check paging on every `auto_generated: true` config before trusting its closures.** The generator
drafts a config from one rendered page and adds no paging, so a config that reads only page 1
still reports a complete fetch and closes every job pushed past it. Found 2026-12-10:
Cognizant read 10 of ~1,860 jobs (needed `?page=N` paging), and Forbes Marshall 3 of 6 (a
"Load more" button; a list page without it was used instead). Look for page links, Next or
Load-more buttons, infinite scroll and a published job count, and compare the links found
with that count. With `paging.url`, also set `paging.next_selector` so a page that renders
empty mid-list marks the run partial instead of ending the list early. Also check that
`job_link_regex` doesn't match non-job links on the cards (E2E Networks matched each job's
`apply?job=` form, fetched and rejected on every run).

For a browser list whose job link is inside an `h2` followed by a metadata paragraph, `list_summary`
can name the date and location selectors within that paragraph. Set `detail_days` to fetch recent
descriptions first and keep older postings from the list. A browser config can set
`minimum_timeout_seconds` for unusually long full-board runs, subject to the scrape ceiling.
`listing_only_links` can map an employer's listing card using a `url_regex` with a stable ID
capture and CSS selectors for `title` and `employment_type`.

A cards adapter can include a subsidiary's published JSON listing in `supplemental_embedded`.
Each source provides its name, ID prefix, listing URL, JSON marker, item and count paths, and
field mappings. An optional `structured_detail` reads the posting description from the job page.

`list_url` can also be the employer's XML sitemap (`render_list: false`): its `<loc>` addresses are
matched against `job_link_regex` like links (MSCI).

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
render_list: true                         # optional: render cards supplied by a public JS job page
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
  when: {field: description_html, regex: '\.\.\.$'}   # optional: open only the pages of these cards
  remove: .share                         # optional: left out before the page is read
  remove_repeats: .duties                # optional: left out when its text is on the page twice
date_formats: {posted_date: human|iso|dmy|ago}   # ago = "3 days ago" (days and hours only); dmy = 25-12-2026; omitted: kept raw only (e.g. "3 months ago")
paging: {url: "https://x.com/careers?page={page}", start: 2}   # optional: more list pages until
#   one adds no new job ({offset} = (page - 1) * size with `size: N`, e.g. Avature jobOffset)
# Set paging.next_selector when every nonfinal page has an explicit next-page control.
# also: {css, parent_text: true} reads the text next to an icon (the matched element's parent);
# detail.description_all: true joins every match of detail.description; detail.fields maps
# field -> spec (same forms as `fields`) read from the job page.
# Cards with no job_id/source_url are merged only when every field matches. Their id comes from
# title and location; id_fields: [role_title, department, ...] when several jobs share those.
# detail.link: {css: a, attr: href} opens the job page through a link that changes on every load
# (ICICI Prudential Life); it is not stored and not used to recognise the job.
# Text and link appear only after clicking a card (Moglix): with paging.next_click, set
# paging.open_card: {card, panel, text}. Each card is opened, and its panel's address and `text`
# HTML can be read as {attr: data-panel-url} and {attr: data-panel-html}.
# A click that leaves the list for a job page (ManpowerGroup, TCS): add id (job number on the card: a
# selector or {attr, regex}), page_id (where the job page shows it; page_id_regex: the part it shows)
# and optionally values: {name: css}, read as {attr: data-panel-<name>}. page_links (the pager's
# numbers) if going back lands on page 1. Needs paging.page_indicator. Jobs with stored text aren't
# opened.
# {css: td, label: Job Title} reads the value immediately after that label within the card.
# {ancestor: 'div.tab-pane', attr: id, map: {deeplearning: Deep Learning}} reads an enclosing
# element; `map` turns a value into the label the page shows for it (unmapped -> null).
```
