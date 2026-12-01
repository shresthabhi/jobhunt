# `backend/jobhunt/api/feed.py`

**Source:** [feed.py](../../../../../backend/jobhunt/api/feed.py)
**In one sentence:** The `GET /feed/jobs` endpoint: a "change feed" that lets another service copy every job and then, on each later call, receive only the jobs that changed since its last call.

## What it does

This is the integration point for downstream services (the planned user-onboarding and resume-matching service). Instead of re-downloading all jobs every time, a consumer keeps its own copy and syncs it in steps:

1. Call `GET /feed/jobs` with no cursor. It gets the oldest changes first, plus a `next_cursor` (a bookmark string).
2. Call again with `?cursor=<next_cursor>` and repeat while `has_more` is `true`.
3. Later (minutes, hours, days), call again with the last `next_cursor`. Only jobs that changed since then come back.

Each item is the full current state of one job (the same fields as `GET /jobs/{id}`). A job reappears in the feed every time it changes: when it is created, edited, closed or reopened. It does **not** reappear just because a scrape saw it again unchanged. `is_active = false` means the job was closed and should be dropped from matching. Because the same job can come back many times, consumers must "upsert" on `id` (insert if new, overwrite if already stored), which makes repeated delivery harmless.

The feed order is `(jobs.updated_at, jobs.id)`. `updated_at` is stamped by `storage.persist_company` at commit time, only for rows whose content or open/closed state actually changed. To avoid a race where a slow concurrent commit lands "behind" a cursor that has already moved past it, rows changed in the last `SETTLE_S` (60) seconds are held back; they show up on a later call.

## Where it fits

- Mounted by [main.py](../main.md) with `app.include_router(feed.router)`.
- Reads the `jobs` table through the `Job` model ([models.py](../models.md)); response shape reuses `JobDetail` from [schemas.py](../schemas.md).
- `updated_at` is written by [storage.py](../storage.md) (`persist_company`), which flushes first (taking SQLite's write lock) and then stamps all touched rows with one timestamp, so feed order matches commit order.
- Uses `utcnow()` from [util.py](../util.md) (naive UTC datetimes, matching how the DB stores them).
- Database session from [db.py](../db.md) (`get_session`).

## Endpoints

| Method + path | Parameters | Returns | Errors |
|---|---|---|---|
| `GET /feed/jobs` | `cursor` (str, optional): bookmark from a previous page. `since` (datetime, optional): start point for a first sync, used only when no `cursor` is given; timezone-aware values are converted to UTC. `limit` (int, 1-2000, default 500): page size. `include_description` (bool, default `true`): `false` blanks `description_text` and `description_html` to make pages smaller. `active_only` (bool, default `false`): skip closed jobs; meant for one-off snapshots only, since a real sync needs to see closures. | `FeedPage`: `items` (list of `FeedItem`), `next_cursor` (str or null), `has_more` (bool). | `422 invalid cursor` if the cursor cannot be decoded. `422` (FastAPI validation) for out-of-range `limit` or a malformed `since`. |

## Functions and classes

### `router`, `SETTLE_S = 60`
- **What it does:** the FastAPI router (tag `feed`) and the hold-back window in seconds.

### `class FeedItem(JobDetail)`
- **What it does:** one feed entry. Identical to `JobDetail` (the full job record); exists so the API schema names it separately. Its `updated_at` is its position in the feed.

### `class FeedPage(BaseModel)`
- **What it does:** one page of the feed.
- **Fields:** `items: list[FeedItem]`; `next_cursor: str | None` (pass back as `?cursor=`); `has_more: bool` (`true` = call again right away, `false` = caught up, poll later).

### `encode_cursor(updated_at, job_pk) -> str`
- **What it does:** turns the last row's `(updated_at, id)` into an opaque string: URL-safe base64 of `"<ISO timestamp>|<id>"`.
- **Side effects:** none.
- **Notes:** the cursor is not signed or encrypted. It is only a bookmark; anyone can decode it.

### `decode_cursor(cursor) -> tuple[datetime, int]`
- **What it does:** reverses `encode_cursor`.
- **Side effects:** none.
- **Notes:** any decoding problem raises `HTTPException(422, "invalid cursor")`.

### `job_feed(cursor, since, limit, include_description, active_only, session) -> FeedPage`
- **What it does:** handles `GET /feed/jobs`.
- **How:**
  1. Start from jobs with a non-null `updated_at` that is at least `SETTLE_S` seconds old.
  2. With a `cursor`: keep rows strictly after it, i.e. `updated_at > ts` OR (`updated_at == ts` AND `id > pk`). The id tie-break matters because one commit stamps many rows with the same timestamp.
  3. Else with `since`: keep `updated_at >= since`.
  4. With `active_only`: keep `is_active = true`.
  5. Order by `(updated_at, id)` and fetch `limit + 1` rows. If the extra row exists, `has_more = true`; it is dropped from the page.
  6. `next_cursor` is built from the last row on the page. If the page is empty, the incoming `cursor` is echoed back unchanged (so the consumer keeps its place).
- **Side effects:** read-only DB query.

## Data in and out

- **Reads:** `jobs` table (all columns, via `JobDetail`), filtered and ordered on `jobs.updated_at` and `jobs.id`.
- **Writes:** nothing.

### Cursor semantics in short

| Situation | What to send | What happens |
|---|---|---|
| First ever sync | nothing (or `since=<UTC time>`) | Oldest changes first. |
| Continue paging | `cursor=<next_cursor>` | Rows strictly after the bookmark. |
| `has_more = true` | call again immediately | More rows are ready. |
| `has_more = false` | wait, then call with the same `next_cursor` | Only later changes come back. |
| Page is empty | keep the cursor you sent | `next_cursor` echoes it. |

## Gotchas and limits

- **Delay of up to a minute:** a change is visible only after it is 60 seconds old (`SETTLE_S`).
- **Not every scrape sighting is a change:** `updated_at` moves only on create/edit/close/reopen. The migration that added the column back-filled it from `last_seen_at`; any row still NULL would never appear in the feed.
- **`since` vs `cursor`:** `since` is ignored whenever `cursor` is present. `since` is inclusive (`>=`), the cursor is exclusive.
- **Empty first page:** if the very first call (no cursor) returns nothing, `next_cursor` is `null`. The same happens when `since` is given and nothing matches: the consumer then has to call again with the same `since`, not with a cursor.
- **`active_only` breaks syncing:** closed jobs are skipped, so a consumer using it would never learn a job closed.
- Cursor timestamps are naive UTC ISO strings; a cursor from another database is meaningless.
