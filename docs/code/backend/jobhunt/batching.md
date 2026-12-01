# `backend/jobhunt/batching.py`

**Source:** [batching.py](../../../../backend/jobhunt/batching.py)
**In one sentence:** Splits the company list into N batches so a day's scraping can be spread out, without putting companies that share one job platform into the same batch.

## What it does

Many companies share a host: dozens use Workday, Darwinbox or Zoho. If all of them were scraped together, that one host would get far more traffic at once. This module groups companies by platform, sorts the groups and the names within each group, and deals them out round-robin (like dealing cards) into N batches. The deal continues across groups, so batch sizes differ by at most one.

The result is *deterministic*: the same company list always gives the same batches. Adding a company can shift a few others into a neighbouring batch.

People number batches from 1 (`--batch 3/9` = third of nine); code numbers them from 0.

## Where it fits

- **Called by:** [scrape.py](scrape.md) for `--batch I/N` (`parse`, `select`, `label`). [api/launcher.py](api/launcher.md) can pass `--batch` to the scrape child. The current scheduler plans chunks with [planner.py](planner.md) instead; batch scopes ("batch I/N") still appear for older runs in [api/scrape_health.py](api/scrape_health.md).
- **Depends on:** [adapters/runner.py](adapters/runner.md) `company_ref` (for the platform, including overrides).
- No database writes, no files.

## Functions and classes

### `assign(companies, n) -> dict[name, batch_index]`
- Maps each company name to a batch in `[0, n)`. With `n <= 1` everything is batch 0. Groups by lower-cased platform (unknown platform = one group).

### `select(companies, index, n) -> list[Company]`
- The companies in batch `index` (0-based), in their original order.

### `parse(spec) -> (index, n)`
- `"3/9"` → `(2, 9)`. Raises `ValueError` if the batch number is not between 1 and N.

### `label(index, n) -> str`
- `(2, 9)` → `"batch 3/9"`; stored as the run's scope.
