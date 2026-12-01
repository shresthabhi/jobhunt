# `backend/jobhunt/util.py`

**Source:** [util.py](../../../../backend/jobhunt/util.py)
**In one sentence:** Two small helpers used across the code: the current time in UTC, and turning a name into a URL-safe "slug".

## What it does

- `utcnow()` returns the current time in UTC as a *naive* datetime (no time-zone attached). All timestamps in the database are stored this way, so everything compares consistently.
- `slugify(value)` turns a company name like "Tata 1mg" into `tata-1mg`: accents are stripped to plain ASCII, every run of other characters becomes `-`, leading/trailing dashes are removed, and the result is lower-cased. An empty result becomes `company`.

## Where it fits

- `utcnow` is used by [checkpoint.py](checkpoint.md), [storage.py](storage.md), [scrape.py](scrape.md), [manual_import.py](manual_import.md), [run_history.py](run_history.md), [discover.py](discover.md), [api/launcher.py](api/launcher.md), [api/feed.py](api/feed.md), [crawl/cooldowns.py](crawl/cooldowns.md) and others.
- `slugify` gives each company its folder name under `data/jobs/` (via [seed.py](seed.md); slugs are made unique there).
