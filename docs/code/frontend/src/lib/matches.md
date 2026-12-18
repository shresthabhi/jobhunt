# `frontend/src/lib/matches.ts`

**Source:** [matches.ts](../../../../../frontend/src/lib/matches.ts)
**In one sentence:** the client functions and TypeScript types for the job-matching endpoints, plus a few small helpers the match pages share.

## What it does

Job matching scores every active job against one resume and sorts the jobs into tiers A, B and C
(no LLM is involved). The backend runs this as a "match run" in a child process and stores the
results. This file is how the console talks to those endpoints: one function per call, each going
through the shared `api()` / `send()` helpers in [api.ts](api.md), and types that describe what
each call returns.

The types mirror the dictionaries built in `backend/jobhunt/api/matches.py` by hand; nothing checks
them against the backend at runtime.

## Where it fits

- Used by [Resumes](../pages/Resumes.md) (the Matches card) and [MatchRun](../pages/MatchRun.md).
- Backend: the endpoints in [api/matches.md](../../../backend/jobhunt/api/matches.md).
- Depends on `api()` / `send()` from [api.ts](api.md) and `utc()` from
  [lastVisit.ts](lastVisit.md).

## API calls

| Function | Call | Returns |
|---|---|---|
| `getScoringConfig()` | `GET /scoring-config` | `ScoringConfigStatus`: `{ok: true, hash}` if `scoring.yaml` loads, else `{ok: false, error}` |
| `startMatch(resumeId)` | `POST /resumes/{id}/matches` | `MatchRun` for the new run (HTTP 202). Fails with 400 on a config error, 409 if the resume is not extracted or a match is already running |
| `getMatchDays(resumeId)` | `GET /resumes/{id}/matches` | `MatchDays`: the resume's runs grouped by match day, plus the id of any queued/running run (for any resume) |
| `getMatchRun(runId)` | `GET /matches/{run_id}` | `MatchRun`. The backend also checks here whether a running run's process is still alive and marks it `failed` (interrupted) if not |
| `getMatchResults(runId, filters)` | `GET /matches/{run_id}/results?tier=…&new=run&remote=true&page&page_size=100` | `Paged<MatchResult>` |
| `matchResultsCsvUrl(runId, {tiers, newInRun, remote})` | link to `GET /matches/{run_id}/results.csv` with the same filters (not fetched; used as a download link) | URL string |
| `newOnDayCsvUrl(resumeId, day, remote)` | link to `GET /resumes/{id}/new.csv?day[&remote=true]` | URL string |
| `getNewOnDay(resumeId, day, {remote, page})` | `GET /resumes/{id}/new?day&page&page_size=100[&remote=true]` | `Paged<MatchNewItem> & {day}`: jobs first matched (tier A or B) for this resume on that day |

## Functions and classes

### Types

| Type | Notes |
|---|---|
| `MatchStatus` | `'queued' \| 'running' \| 'ok' \| 'failed'`. |
| `Tier` | `'A' \| 'B' \| 'C'`. |
| `MatchRunSummary` | One run as listed: id, resume, `match_day`, `reason` (`manual` or `config_change`), status, `stage` (progress text while running), `error`, counts (`active_jobs`, `shortlisted`, `tier_a`/`b`/`c`, `new_in_run`, `new_in_day`), `config_hash`, `created_at`, `finished_at`, `duration_s`. Counts are `null` until the run finishes. |
| `MatchRun` | Summary plus `embedding_model`, the resume's schema version and extraction time, `started_at`, `resume_name` (the resume's filename) and `config`: `{hash, body, raw_text, is_current}`. `raw_text` is the `scoring.yaml` text the run used; `is_current` says whether it equals the file on disk now. |
| `MatchDay` | `{match_day, result_run_id, new_today, runs}`. `result_run_id` is the day's latest `ok` run ("the day's result"), or `null`. `new_today` counts jobs first matched that day. |
| `MatchDays` | `{active_run_id, days}`, days newest first. |
| `MatchResult` | One scored job in a run: `tier`, `score`, the four part scores and their pieces (`title_score` from `title_overlap` and `title_emb`; `req_score` from `req_keyword` and `req_embedding`; `exp_score` with `exp_min`/`exp_max`/`exp_source`; `recency_score` with `age_days`), `matched_resume_title`, `skills_matched`, `skills_missing`, `new_in_run`, `new_in_day`, and job fields joined in (`company_name`, `role_title`, `location_raw`, `workplace_type`, `sort_date`, `apply_url`). |
| `MatchNewItem` | `MatchResult` plus `first_matched_at`. |
| `Paged<T>` | `{total, page, page_size, items}`. |
| `ScoringConfigStatus` | See `getScoringConfig()` above. |
| `ResultFilters` | `{tiers, newInRun, remote, page}`, the input to `getMatchResults`. |

### `PAGE_SIZE` (constant)
- 100. Sent as `page_size` on both result calls and passed to the `Pager`.

### `isActive(status) -> boolean`
- **What it does:** true for `queued` and `running`. Both pages use it to decide whether to poll.

### `errorText(e) -> string`
- **What it does:** removes the `"<status>: "` prefix that `api()` puts on error messages, so
  `"409: a match is already running: …"` becomes `"a match is already running: …"`.
- **Notes:** it cuts only up to the first `": "`, and only if the text before it is three digits.
  The rest is kept unchanged, because the detail itself can contain `": "` (for example a
  `scoring.yaml` validation message). Any other error message is returned as is.

### `getMatchResults(runId, f)`
- **What it does:** builds the query string: one `tier=` per selected tier, `new=run` if
  `newInRun`, `remote=true` if `remote`, then `page` and `page_size`.
- **Notes:** if no tier is sent, the backend returns tiers A and B. The MatchRun page always sends
  at least its defaults.

### `getNewOnDay(resumeId, day, {remote, page})`
- **What it does:** `day` is the run's `match_day` (`YYYY-MM-DD`); `remote=true` is added only when set.

### `matchResultsCsvUrl(runId, f)` and `newOnDayCsvUrl(resumeId, day, remote)`
- **What it does:** the `/api/...csv` URL for the current filters, with the same query string as
  `getMatchResults` / `getNewOnDay` minus paging. The page puts it in an `<a href>`, so the
  browser downloads the file using the backend's `Content-Disposition` file name.

### `fmtDuration(s) -> string`
- **What it does:** `'—'` for `null`; whole seconds under 90 s (`"42s"`); otherwise minutes and
  seconds (`"3m 5s"`).

### `utcTime(d) -> string`
- **What it does:** the local time of day of a backend UTC timestamp, hours and minutes in the
  browser's locale (for example "14:05"). Used for run times in the day list.

## Data in and out

- Network requests only; no browser storage.
