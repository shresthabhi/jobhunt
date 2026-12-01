# `backend/jobhunt/seed.py`

**Source:** [seed.py](../../../../backend/jobhunt/seed.py)
**In one sentence:** Loads the input company list (a CSV file) into the `companies` table; safe to run again and never overwrites what discovery found live.

## What it does

The project starts from a spreadsheet of companies (`data/input/companies.csv` by default) that says, for each company, its sector, website, careers page and which job platform it *claims* to use. `make seed` (or `python -m jobhunt.seed [path]`) reads it and creates or updates one `companies` row per company name.

It is *idempotent*: running it twice gives the same result. A company is matched by exact name. A new company gets a unique slug (a URL-safe short name, used for its folder under `data/jobs/`); if the slug is taken, `-2`, `-3`… is appended.

The CSV's claims are stored in separate `csv_*` columns. The live findings from discovery and scraping (`detected_platform`, `board_token`, `status`, and so on) are never touched. `careers_url` is only filled from the CSV if the row has none yet, so a URL corrected by discovery is kept.

## Where it fits

- **Run by:** `make seed` (also part of `make setup`).
- **Depends on:** [settings.py](settings.md) (`input_csv`), [db.py](db.md), [models.py](models.md), [util.py](util.md) `slugify`.
- **Followed by:** [discover.py](discover.md) (finds the real platform) and [scrape.py](scrape.md).
- **DB tables:** `companies` (insert/update).
- **Files read:** the input CSV (UTF-8, a leading byte-order mark is allowed).

## Functions and classes

### `_clean(v) -> str | None`
- Strips spaces; an empty value becomes `None` (stored as NULL, never as an empty string).

### `seed_companies(csv_path=None) -> (created, updated)`
- **What it does:** reads every row; for each `company_name` creates the company if new, then sets these columns from the CSV:
  - `sector` ← `sector`, `technology_focus` ← `technology_focus`, `website` ← `website`
  - `careers_url` ← `careers_url` (only if currently empty)
  - `csv_platform` ← `ats_platform`, `csv_board_token` ← `ats_board_token`, `csv_api_endpoint` ← `api_endpoint`, `csv_verification_status` ← `verification_status`, `csv_confidence` ← `confidence`, `csv_notes` ← `notes`
- **Returns:** how many companies were created and how many already existed.
- **Side effects:** one commit to `companies`.

### `__main__`
- Optional first argument is the CSV path. Prints `companies: N created, M updated`.

## Gotchas and limits

- `sector`, `technology_focus` and `website` are overwritten from the CSV on every run (a blank CSV cell sets them to NULL).
- Companies removed from the CSV are not deleted.
- Renaming a company in the CSV creates a new company row; the old one stays.
