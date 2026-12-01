# `backend/jobhunt/crawl/recording.py`

**Source:** [recording.py](../../../../../backend/jobhunt/crawl/recording.py)
**In one sentence:** Records real HTTP responses (and browser-rendered pages) into a fixture folder, and replays them later so adapter tests run without any network access.

## What it does

Adapter tests need realistic inputs, but calling live job sites in tests would be slow, flaky and impolite. This module provides two stand-ins for [PoliteClient](polite.md) with the same `request/get/get_html/post` methods:

- **`RecordingClient`** wraps a real `PoliteClient`. Every response is passed through to the adapter as usual and also saved as a JSON file in a fixture folder, with an `index.json` listing what each file is.
- **`ReplayClient`** reads those files back. An adapter run against it behaves as if it were online. A request that was never recorded gets an empty 404 response and is added to `missed`, so a test can report exactly what was not captured.

Both also handle pages rendered by a real browser (Playwright): `save_rendered` stores the final URL and HTML, `rendered` returns them.

Each saved response is keyed by a short hash of method, URL, JSON body, `Accept` header and (only for form posts) the form data. Form data is added only when present so that keys of older fixtures stay unchanged.

## Where it fits

- Used by [adapters/record_fixture.py](../adapters/record_fixture.md) (record and replay commands) and by the adapter tests (`backend/tests/test_adapters.py`).
- [adapters/generic_browser.py](../adapters/generic_browser.md) calls `client.rendered(url)` / `client.save_rendered(...)` when it detects these clients.
- Wraps [polite.py](polite.md) `PoliteClient`; returns `CachedResponse` objects.

## Functions and classes

### `_key(method, url, json_body, accept, form=None) -> str`
- First 16 hex characters of a SHA-1 over `"<method> <url> <json body> <accept>"` (+ `" form=<json>"` for form posts). Browser renders use method `RENDER`.

### `class RecordingClient`
- `__init__(inner, fixture_dir, max_text=400_000)`: creates the folder, loads an existing `index.json`, and exposes `inner.limiter` and `inner.robots` so code that uses them still works.
- `async request(method, url, *, json_body=None, form=None, headers=None, use_cache=True, detail=False)`: calls the real client, writes `<key>.json` (the response with `from_cache` forced to `False`), updates `index.json` (`key -> "METHOD url"`), returns the response.
- `get`, `get_html` (adds an HTML `Accept` header, same as `PoliteClient.get_html`), `post`: shortcuts.
- `save_rendered(url, final_url, html)`: stores a browser-rendered page as `{final_url, html}` under a `RENDER` key.

### `class ReplayClient`
- `__init__(fixture_dir)`: `missed` starts empty.
- `async request(...)`: returns the stored response (`from_cache=True`), or `CachedResponse(url, 404, {}, "")` and records the miss.
- `get`, `get_html`, `post`: shortcuts.
- `rendered(url) -> tuple[str, str] | None`: `(final_url, html)` for a recorded render, or `None` (and a miss).

## Data in and out

- **Files written (recording):** `<fixture_dir>/<key>.json` and `<fixture_dir>/index.json`.
- **Files read (replay):** the same.
- **Network:** only through the wrapped `PoliteClient` when recording.

## Gotchas and limits

- The `max_text` parameter is stored but never used; recorded bodies are not truncated.
- Neither client implements `download()`, and `ReplayClient` has no `limiter` or `robots` attributes; adapter code that uses those would fail under replay.
- The key ignores headers other than `Accept`, mirroring the cache key in `PoliteClient`.
- Recording calls the real client with its cache enabled by default, so a "recording" may capture a cached response; `record_fixture.py` creates its inner client with a TTL of 0 to avoid that.
