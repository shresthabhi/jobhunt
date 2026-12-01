# `backend/jobhunt/adapters/registry.py`

**Source:** [registry.py](../../../../../backend/jobhunt/adapters/registry.py)
**In one sentence:** Finds every adapter class in the `adapters` folder automatically and answers "which adapter handles this company?".

## What it does

When the program starts, this module looks through every Python file in `backend/jobhunt/adapters/`, imports it, and keeps one instance of each class that looks like an adapter (it has `name`, `can_handle`, `fetch_jobs` and `normalize`). Adding a new platform is therefore just adding a file; there is no central list to edit.

The adapters are kept in a fixed order. Platform adapters come first; generic, config-driven adapters come after them; the browser-based last-resort adapter comes last. To pick an adapter for a company, the registry asks each one in that order "can you handle this company?" and returns the first that says yes.

## Where it fits

- Used by [scrape.py](../scrape.md) (`adapter_for` for every company, and to filter by `--adapter`), [planner.py](../planner.md), [reports.py](../reports.md) and the scrape-health API ([api/scrape_health.py](../api/scrape_health.md)) via `adapter_for`.
- [record_fixture.py](record_fixture.md) uses `adapter_by_name`.
- Depends on [base.py](base.md) for `CompanyRef` and `JobAdapter`.
- No database or files touched (other than importing Python modules).

## Functions and classes

### `_SKIP` (constant)
- Module names that are not adapters and are never imported by discovery: `base`, `registry`, `runner`, `schema_org`, `record_fixture`, `gen_browser_configs`. Modules whose names start with `_` (such as `__init__`) are skipped too.

### `_discover() -> list[JobAdapter]`
- **What it does:** Imports each module in the package (in alphabetical order of module name), and for each class *defined in that module* (not imported into it) that has all four adapter members, creates one instance.
- **Returns:** the list of adapter instances, sorted by their optional `priority` attribute (missing means 0). The sort is stable, so adapters with the same priority stay in alphabetical module order.
- **Side effects:** imports every adapter module (which may import heavier libraries, e.g. Playwright for the browser adapter).
- **Notes:** Current priorities: all platform adapters 0; `custom_json`, `html_cards`, `html_table` 5; `generic_browser` 10.

### `ADAPTERS` (constant)
- The ordered adapter list, built once when the module is first imported.

### `adapter_for(company: CompanyRef) -> JobAdapter | None`
- **What it does:** Returns the first adapter in `ADAPTERS` whose `can_handle(company)` is true, or `None` if none fits (the scraper then reports the company as `NO_ADAPTER`).
- **Side effects:** none, though config-driven adapters' `can_handle` reads `custom_configs/{slug}.yaml` from disk.

### `adapter_by_name(name: str) -> JobAdapter | None`
- **What it does:** Looks an adapter up by its `name` (e.g. `"greenhouse"`). Returns `None` if there is no such adapter.

## Data in and out

- Reads nothing itself beyond the Python modules in its folder.

## Gotchas and limits

- The instances in `ADAPTERS` are shared. [scrape.py](../scrape.md) creates a fresh instance (`type(proto)()`) for each company so per-run attributes like `last_note` and `partial` do not leak between companies; other callers use the shared instance.
- Order decides ties. If a company matches two adapters (for example a platform adapter by `platform` and a config adapter by a `custom_configs` file), the platform adapter wins because it has the lower priority number.
- An adapter class is detected by duck typing (it has the right attribute names), so a helper class in an adapter module that happened to have the same four names would also be registered.
