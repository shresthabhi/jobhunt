# `frontend/src/lib/filters.ts`

**Source:** [filters.ts](../../../../../frontend/src/lib/filters.ts)
**In one sentence:** converts the Jobs page's filters to and from the URL query string, so a search can be bookmarked, shared, and undone with the Back button.

## What it does

The Jobs page keeps no filter state of its own: the URL is the state. This file defines which query
parameters count as filters, splits them into multi-value ("list") and single-value ("scalar") keys,
and converts between `URLSearchParams` and a plain object. It also builds a short human-readable
summary of a filter set.

## Where it fits

- Used by [Jobs](../pages/Jobs.md) for reading/writing the URL and building `GET /jobs`, `GET /export` calls.
- The parameter names match the backend's `job_filters()` in
  [query.md](../../../backend/jobhunt/api/query.md).

## Functions and classes

### `LIST_KEYS`, `SCALAR_KEYS` (constants)
- **List keys** (may repeat, e.g. `?country=India&country=unknown`): `company`, `platform`,
  `country`, `city`, `workplace`, `employment_type`, `exclude`.
- **Scalar keys**: `q`, `posted_within_days`, `experience`, `has_salary`, `include_closed`,
  `profile`, `seen_after`, `run_id`, `sort`, `order`.
- **Notes:** `page` is deliberately not a filter; changing a filter resets paging.

### `paramsToFilters(sp) -> FilterMap`
- **What it does:** reads only the known keys from a `URLSearchParams`. List keys always become
  arrays (empty values dropped, key omitted if nothing left); scalar keys are kept only if non-empty.

### `filtersToParams(f) -> URLSearchParams`
- **What it does:** the reverse: arrays are appended one value per entry, strings set once; empty
  values skipped.

### `describeFilters(f) -> string`
- **What it does:** e.g. `"search: python · country: India, unknown"`, using friendlier labels for
  some keys (`posted within (days)`, `my experience (yrs)`, `salary stated`, `new since`, `new in run`,
  `type`…). Ignores `sort`/`order`. Returns `"all jobs"` when empty.
- **Notes:** no current page imports it (it was used by the removed saved-searches feature).
  Some labels ("my experience", "my profile") are phrased for a personal user.
