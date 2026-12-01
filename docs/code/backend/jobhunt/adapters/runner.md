# `backend/jobhunt/adapters/runner.py`

**Source:** [runner.py](../../../../../backend/jobhunt/adapters/runner.py)
**In one sentence:** Turns a database `Company` row into the `CompanyRef` that adapters use, applying hand-written corrections from `overrides.yaml` on top.

## What it does

Discovery (the step that works out which ATS each company uses) stores its findings in the `companies` table. Sometimes discovery is wrong or incomplete: a company moved platforms, embeds another vendor's board, or uses an account name discovery could not see. Those fixes live in [overrides.yaml](overrides.md), keyed by exact company name.

`company_ref` reads a `Company` row and builds a `CompanyRef` (see [base.py](base.md)). For each of `platform`, `board_token`, `api_endpoint` and `careers_url`, the override value is used if the company has an entry that sets that key; otherwise the value from the database is used. An override can set a key to `null` on purpose (e.g. `board_token: null`), and that `null` wins.

The module docstring also says it can "run one company", but the code only builds the reference. Running a company lives in [scrape.py](../scrape.md) (`run_company`).

## Where it fits

- Called by [scrape.py](../scrape.md), [planner.py](../planner.md), [batching.py](../batching.md), [reports.py](../reports.md), [manual_import.py](../manual_import.md), [api/scrape_health.py](../api/scrape_health.md) and [record_fixture.py](record_fixture.md).
- Reads [overrides.yaml](overrides.md) from this folder.
- Reads the `Company` model from [models.py](../models.md) (fields `name`, `slug`, `detected_platform`, `board_token`, `api_endpoint`, `careers_url`); it does not query the database itself.

## Functions and classes

### `OVERRIDES` (constant)
- Path to `overrides.yaml` next to this file.

### `overrides() -> dict`
- **What it does:** Loads `overrides.yaml` as a dictionary (`{}` if the file is missing or empty).
- **Side effects:** reads the file once; the result is cached for the life of the process (`lru_cache`). Edits to the YAML need a restart of the process (API server or scrape) to take effect.

### `company_ref(c: Company) -> CompanyRef`
- **What it does:** Builds the adapter-facing description of a company with overrides applied.
- **Inputs:** a `Company` ORM object.
- **Returns:** a `CompanyRef` with `name`, `slug`, and the four overridable fields. The incremental hints (`last_success_at`, `known_ids`) are left empty here; [scrape.py](../scrape.md) adds them later when needed.
- **Side effects:** none (beyond the first, cached file read).

## Data in and out

- Reads: `backend/jobhunt/adapters/overrides.yaml`.
- Writes: nothing. Overrides are applied in memory each time; the `companies` table keeps discovery's original values.
