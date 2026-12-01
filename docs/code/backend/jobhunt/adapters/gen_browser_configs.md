# `backend/jobhunt/adapters/gen_browser_configs.py`

**Source:** [gen_browser_configs.py](../../../../../backend/jobhunt/adapters/gen_browser_configs.py)
**In one sentence:** A developer command that drafts `type: browser` config files for companies whose careers pages are custom HTML, by looking at the pages discovery already saved and guessing which links are job links.

## What it does

Some companies have no recognised ATS; their jobs only appear as links on their own careers page, sometimes only after JavaScript runs. The [generic_browser](generic_browser.md) adapter can read such sites, but it needs a small config per company: which page lists the jobs (`list_url`) and which links on it are job pages (`job_link_regex`, a *regular expression*, i.e. a text pattern).

Writing those by hand for dozens of companies is slow, so this tool drafts them. For each company that discovery marked `NEEDS_BROWSER` with platform `Custom (HTML)`, it loads every page discovery rendered and cached, collects the links that look like job links, picks the page with the most of them, and finds the URL prefix most of those links share (for example `https://example.com/careers/job/`). That prefix becomes the regex. The result is written to `custom_configs/{slug}.yaml` with `auto_generated: true` and an `evidence` line saying how many links matched.

The drafts are meant to be reviewed by a person. A comment in the code notes the heuristic has produced bad configs before (links to job marketplaces, app stores or other companies), which were removed by hand.

Usage (from `backend/`):

    uv run python -m jobhunt.adapters.gen_browser_configs [--force]

## Where it fits

- Writes files read by [generic_browser.py](generic_browser.md) (see [custom_configs/README.md](custom_configs/README.md)).
- Uses `CONFIG_DIR` from [custom_json.py](custom_json.md), the link patterns `JOB_LINK` and `SKIP_HREF` from [discovery/browser.py](../discovery/browser.md), `is_forbidden_host` from [discovery/platforms.py](../discovery/platforms.md), and `data_dir` from [settings.py](../settings.md).
- Not imported by the running app; [registry.py](registry.md) skips it.

## Functions and classes

### `job_links(html, base) -> list[str]`
- **What it does:** Lists unique absolute links on a page that look like job pages.
- **Inputs:** page HTML and the page's final URL (to resolve relative links).
- **Returns:** links, in page order, that start with `http`, match discovery's `JOB_LINK` pattern, do not match `SKIP_HREF`, are not on a forbidden host, and are not the page itself. Fragments (`#...`) and trailing slashes are removed.

### `link_regex(links) -> tuple[str, int] | None`
- **What it does:** Finds the largest group of links that share scheme, host and the first one or two path segments.
- **Returns:** a regex like `^https://host/careers/job/[^?#]+` and the number of links in the group; `None` if no group has at least two links. Ties go to the longer (more specific) prefix.

### `main(force) -> None`
- **What it does:** Generates the config files.
- **Inputs:** `force` = overwrite configs that already exist (`--force` on the command line).
- **Side effects:** reads `data/discovery/discovery_results.csv`, the per-company JSON files in `data/discovery/raw/`, and cached rendered pages `data/cache/pages/{slug}/p{i}.html`; writes `backend/jobhunt/adapters/custom_configs/{slug}.yaml`; prints skipped companies and a summary.

## Data in and out

- **Reads:** `data/discovery/discovery_results.csv` (columns `status`, `detected_platform`, `company_name`), `data/discovery/raw/*.json` (`company_name`, `slug`, `pages[].final_url`), `data/cache/pages/{slug}/p{i}.html`.
- **Writes:** `custom_configs/{slug}.yaml` with keys `type: browser`, `auto_generated: true`, `list_url`, `job_link_regex`, `evidence`.
- **Network:** none.

## Gotchas and limits

- Configs that already exist are left alone unless `--force` is given, so hand-edited configs are safe by default.
- For each company it scans every file in `data/discovery/raw/` until it finds the matching `company_name`; if none matches, the generator stops with a Python `StopIteration` error instead of skipping that company.
- The output is a heuristic draft. Of the 40 `type: browser` configs currently in the folder, 32 still carry `auto_generated: true`.
