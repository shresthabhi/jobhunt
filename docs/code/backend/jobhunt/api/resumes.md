# `backend/jobhunt/api/resumes.py`

**Source:** [resumes.py](../../../../../backend/jobhunt/api/resumes.py)
**In one sentence:** The `/resumes` endpoints: upload a resume file, extract it with the LLM on request, list and read stored resumes, serve the original file, and mark a resume as test or real.

## What it does

Uploading and extracting are two separate steps on purpose. **Upload** only stores the file and
creates a `resume_profiles` row (`status = uploaded`); no LLM is called. **Extract** is started by
the user ("Extract content" on the Resumes page): it sends the stored file to the LLM through
[resume/extract.py](../resume/extract.md), derives numbers with
[resume/compute.py](../resume/compute.md), and stores both on the row. Running it again replaces
the previous result.

Extraction runs **inside the request** (the handler is `async` and awaits the LLM call, about
20–50 seconds). Before the call it sets `status = extracting` and commits, so the list, which the
page polls every 3 seconds, shows it while it runs. This is different from job matching, which
runs in a separate process ([matches.py](matches.md)).

Files are stored once per content: the name is the SHA-256 of the bytes, so uploading the same
file twice creates two rows that share one file.

Starting a match for a resume is in [matches.py](matches.md) (`POST /resumes/{id}/matches`); it
requires `status = ok` from this module's extraction.

## Where it fits

- Mounted by [main.py](../main.md).
- Uses [resume/extract.py](../resume/extract.md) (`extract`, `MEDIA_TYPES`),
  [resume/compute.py](../resume/compute.md) (`compute`), [resume/schema.py](../resume/schema.md)
  (`SCHEMA_VERSION`), [db.py](../db.md) (`get_session`), [models.py](../models.md)
  (`ResumeProfile`), [settings.py](../settings.md) (`data_dir`, `resume_model`).
- Called by the [Resumes page](../../../frontend/src/pages/Resumes.md) (upload through
  `uploadResume()` in `frontend/src/lib/resume.ts`, the rest through [api.ts](../../../frontend/src/lib/api.md)).
- **DB table:** `resume_profiles` (insert, read, update).
- **Files:** writes and reads `data/resumes/{sha256}{ext}`.

## Endpoints

| Method + path | Parameters | Returns | Errors |
|---|---|---|---|
| `POST /resumes` | multipart form: `file` (required), `is_test` (bool, default `true`) | the new profile (full form, `parsed`/`computed` null) | `415 Upload a .pdf, .txt, .md file` (other extensions); `400 The file is empty`; `413 The file is over 10 MB` |
| `POST /resumes/{profile_id}/extract` | `profile_id` (path) | the profile after extraction (full form), whether it succeeded or failed | `404 No such resume`; `410 The uploaded file is no longer on disk`. An LLM failure is **not** an HTTP error: the row gets `status = failed` and `error`, and is returned with 200 |
| `GET /resumes` | `is_test` (optional bool: `true` only test, `false` only real, absent all) | list of profiles, newest first, **short form** (no `parsed`/`computed`) | none |
| `GET /resumes/{profile_id}` | `profile_id` (path) | one profile, full form | `404 No such resume` |
| `GET /resumes/{profile_id}/file` | `profile_id` (path) | the original upload, served inline with its media type and filename (PDF or plain text only, never HTML) | `404 No such resume`; `410 The uploaded file is no longer on disk` |
| `PATCH /resumes/{profile_id}` | JSON body `{"is_test": bool}` | the updated profile, full form | `404 No such resume`; `422` for a missing or invalid body |

All error bodies are FastAPI's `{"detail": "<text>"}`. There is no delete endpoint.

### The profile object (`_out`)

| Field | Meaning |
|---|---|
| `id`, `filename`, `is_test`, `created_at` | The upload |
| `status`, `error` | `uploaded` → `extracting` → `ok` / `failed`; `error` is `"<ExceptionType>: <message>"` when failed |
| `model`, `schema_version` | Model string and schema version of the last extraction |
| `input_tokens`, `output_tokens`, `reasoning_tokens`, `cost_usd`, `duration_s`, `extracted_at` | Cost and time of the last extraction (`output_tokens` includes reasoning) |
| `name`, `headline` | Shortcuts: `parsed.facts.contact.name` and `parsed.inferred.headline`, or null |
| `parsed`, `computed` | Full form only: the stored `ParsedResume` and `ResumeComputed` JSON |

## Functions and classes

### `MAX_BYTES = 10 MB`
Upload size limit.

### `_out(p, full=True) -> dict`
- Builds the profile object above. `full=False` (the list) leaves out `parsed` and `computed`.

### `upload_resume(file, is_test, session)`
- `POST /resumes`. Checks the extension against `MEDIA_TYPES`, reads the whole file, refuses empty
  or oversized files, hashes it, writes `data/resumes/{sha256}{ext}` if that file does not exist
  yet, and inserts the row (`media_type` from the extension, `file_path` relative to `data/`).

### `extract_resume(profile_id, session)`
- `POST /resumes/{id}/extract`.
  1. Loads the row (404) and checks the file is on disk (410).
  2. Sets `status = extracting`, clears `error`, commits.
  3. Calls `extract(bytes, media_type)` and times it.
  4. **On success:** `status = ok`; `model`, `schema_version = SCHEMA_VERSION`, `parsed`,
     `computed = compute(parsed.facts)`, token counts and cost.
     **On any exception:** logged with its traceback; `status = failed`, `error`, and `model` set
     to the configured model. `parsed` and `computed` keep the previous successful result.
  5. Sets `duration_s` and `extracted_at`, commits, returns the profile.

### `list_resumes(is_test, session)`, `get_resume(profile_id, session)`
- `GET /resumes` and `GET /resumes/{id}`.

### `resume_file(profile_id, session)`
- `GET /resumes/{id}/file`: a `FileResponse` with `Content-Disposition: inline`, so a PDF opens in
  the browser tab.

### `class ResumePatch`, `update_resume(profile_id, body, session)`
- `PATCH /resumes/{id}`: sets `is_test` only.

## Gotchas and limits

- **A failed re-extract blocks matching.** The previous `parsed` data stays and the page still
  shows it, but `status` is `failed`, and `POST /resumes/{id}/matches` requires `ok` (409
  "Extract the resume first") until an extraction succeeds.
- **A stopped API leaves `extracting` behind.** If the API process stops during the LLM call,
  nothing resets the status. Extracting again fixes it.
- `extracted_at` and `duration_s` are set on failures too, so they describe the last attempt,
  not the last success.
- Two extractions of the same resume at once are not prevented; the last one to finish wins.
- The file type is decided by the extension only; the content is not inspected.
- No authentication: anyone who can reach the API can read every stored resume.
