# `backend/jobhunt/adapters/schema_org.py`

**Source:** [schema_org.py](../../../../../backend/jobhunt/adapters/schema_org.py)
**In one sentence:** Small helpers that pull a schema.org `JobPosting` out of a web page, from JSON-LD or from microdata.

## What it does

Many job pages include machine-readable job data in the schema.org format (a shared vocabulary that search engines read). It comes in two forms: **JSON-LD**, a `<script type="application/ld+json">` block of JSON, and **microdata**, `itemprop="..."` attributes on the visible HTML. This module finds a `JobPosting` in either form and returns it as a Python dict, plus a helper that turns its location into readable text. It is not an adapter itself (the registry skips it); several adapters use it.

## Where it fits

- Used by [generic_browser.py](generic_browser.md) and [phenom.py](phenom.md) (`job_posting`), [successfactors.py](successfactors.md) (`microdata_job_posting`), and other adapters (freshteam, jazzhr, recruiterflow, smartrecruiters), plus `tools/inspect_site.py`.
- Excluded from adapter discovery in [registry.py](registry.md).
- No network, database or file access.

## Functions and classes

### `_walk(obj)`
Yields every dict nested anywhere inside a JSON value (JSON-LD often wraps postings in `@graph` lists).

### `_is_posting(d) -> bool`
`@type` is `"JobPosting"` or a list containing it.

### `jsonld_job_posting(html) -> dict | None`
Parses each JSON-LD script (invalid JSON is skipped) and returns the first `JobPosting` dict found, unchanged.

### `microdata_job_posting(html) -> dict | None`
Finds the first element whose `itemtype` contains `schema.org/JobPosting` and builds a flat dict of `itemprop -> value` (first occurrence wins). `<meta>` tags give their `content`; `description`, `responsibilities`, `qualifications`, `incentiveCompensation` keep the element's HTML; other properties use the `content` attribute or the text. Nested items (such as address parts) end up flat, e.g. `addressLocality` directly in the dict.

### `job_posting(html) -> dict | None`
JSON-LD first, then microdata.

### `posting_location(p) -> str | None`
Readable location: for JSON-LD, each `jobLocation` (one or a list) becomes "locality, region, country" (a string address is used as is; a country given as `{name: ...}` is unwrapped), joined with "; " and de-duplicated. For microdata (no `jobLocation` dict/list), the flat `addressLocality`, `addressRegion`, `addressCountry`.

## Data in and out

Input: an HTML string. Output: a dict with whatever schema.org properties the page provides (e.g. `title`, `description`, `datePosted`, `validThrough`, `employmentType`, `jobLocation`, `identifier`, `url`). No normalisation is done here.

## Gotchas and limits

- Only the first JobPosting on a page is returned.
- JSON-LD `datePosted` is sometimes an SEO refresh date rather than the real posting date; [phenom.py](phenom.md) ignores it for that reason.
