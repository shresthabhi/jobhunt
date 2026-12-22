# `frontend/src/pages/Resumes.tsx`

**Source:** [Resumes.tsx](../../../../../frontend/src/pages/Resumes.tsx)
**In one sentence:** the resumes page (`/resumes` and `/resumes/:id`): upload a resume, extract it with the LLM, read the extracted profile, and start and list job-match runs for it.

## What it does

The page has two columns. The left column holds an upload box and the list of uploaded resumes. The
right column shows the selected resume (`/resumes/:id`), or a short explanation when none is
selected (`/resumes`).

Uploading only stores the file. Extraction is a separate step the user starts with a button: the
backend sends the file to an LLM, which returns the resume's facts as written plus its own
judgement (seniority, target roles). This takes about 20–30 seconds. Once a resume is extracted, the
page shows the profile in cards and a **Matches** card, which scores every active job against this
resume (without an LLM) and lists past runs by day.

## Where it fits

- Routes `/resumes` and `/resumes/:id` in [App.tsx](../App.md) ("Resumes" in the header).
- Links to [MatchRun](MatchRun.md) (`/resumes/:id/matches/:runId`) and imports its `StatusBadge` and
  `ReasonBadge`.
- Uses [lib/matches.ts](../lib/matches.md) for the matching calls,
  [lib/resume.ts](../../../../../frontend/src/lib/resume.ts) (types mirroring the backend's resume
  schema, `uploadResume()`, date and location formatters), [api.ts](../lib/api.md) (`api()`,
  `send()`) and [ui.tsx](../components/ui.md) (`Badge`, `Card`, `Stat`, `ErrorBox`, `Loading`,
  `ago`, `fmtDate`).
- Backend: [api/resumes.py](../../../backend/jobhunt/api/resumes.md) (upload, extract, read, file, test flag) and
  [api/matches.md](../../../backend/jobhunt/api/matches.md) (matching).

## API calls

| Call | When | Purpose |
|---|---|---|
| `POST /resumes` (multipart: `file`, `is_test`) | file dropped or picked | Stores the upload. Sent with `fetch` directly by `uploadResume()`, because `api()` sends JSON. |
| `GET /resumes` | on load (query key `['resumes']`) | The sidebar list. |
| `GET /resumes/{id}` | when a resume is selected; every 3 s while its status is `extracting` | The full profile (query key `['resume', id]`). Polling means an extraction started elsewhere shows up when it finishes. |
| `POST /resumes/{id}/extract` | "Extract content" / "Re-extract" | Runs the LLM; the response is the updated profile. |
| `PATCH /resumes/{id}` `{is_test}` | test toggle | Marks the resume as a test or real resume. |
| `GET /resumes/{id}/file` | plain link on the filename | The original upload in a new tab. |
| `GET /resumes/{id}` | plain "JSON" link | The stored profile as JSON in a new tab. |
| `GET /scoring-config` | Matches card: on load, on every window focus, after every POST | Whether `scoring.yaml` loads; enables or disables the button. |
| `GET /resumes/{id}/matches` | Matches card (query key `['match-days', id]`) | Runs grouped by day and `active_run_id`. |
| `GET /matches/{active_run_id}` | every 2 s while a run is queued/running | Progress of the running run (any resume). |
| `POST /resumes/{id}/matches` | "Find matching jobs" | Starts a run. |

## What the user sees

1. **Upload box**: drop a PDF, TXT or MD file or click to pick one. A "Mark as test resume" checkbox
   (on by default) sets `is_test` on the upload. On success the page opens the new resume. Errors
   (wrong type, empty file, over 10 MB) show under the box.
2. **Resume list**: each entry shows the extracted name, or the filename if not extracted; a "test"
   badge; a status badge unless the status is `ok` ("not extracted", "extracting", "failed"); and
   the filename with the upload age. The selected resume is highlighted.
3. **Not extracted yet**: the filename, the test toggle, a link to the file, the upload age, an
   explanation, any extraction error, and a blue "Extract content" button.
4. **Extracted profile**:
   - Header: the name and headline from the resume, contact details and links, then a meta line:
     test toggle, file link, model, extraction time in seconds, input/output tokens (and thinking
     tokens), approximate cost, when it was extracted, a "JSON" link, "Show raw output" (the parsed
     and computed JSON) and a small "Re-extract" button. If the last extraction failed, a red note
     says the page is showing the previous result.
   - **Matches** card (see below). Hidden while an extraction is running.
   - **Summary** (as written), **Inferred by the model** (seniority with its reason, primary
     function, domains, target roles grouped as core / adjacent / stretch with reasons, strengths,
     search keywords), **Computed from dates** (years of experience with and without internships,
     highest degree, years since graduation), **Experience**, **Skills** (grouped by category,
     coloured by evidence: used in experience, used in a project, listed only; years used and last
     used year where computed), **Education**.
   - A two-column grid of the smaller sections, each shown only if it has items: Projects,
     Extracurriculars, Certifications, Awards, Publications, Interests and languages, Other sections.

### The Matches card

- **"Find matching jobs" button.** Disabled while:
  - any match run is queued or running, for any resume (only one run at a time is allowed);
  - `GET /scoring-config` reports an error. The error is shown under the button as
    "scoring.yaml: <error>";
  - the config status is still loading, or the POST is in flight ("Starting…").
- **Config status refresh.** The config query uses `staleTime: 0` and
  `refetchOnWindowFocus: 'always'`, and is invalidated after every POST, success or error. So after
  fixing `scoring.yaml` in an editor, switching back to the browser re-enables the button without a
  reload.
- **Start.** On success (HTTP 202) the day list is invalidated and the page navigates to the new
  run's [MatchRun](MatchRun.md) page. On failure (400 config error, 409 "Extract the resume first"
  or "a match is already running") the message is shown under the button through `errorText()`,
  which strips only the `"<status>: "` prefix.
- **Running indicator.** While `active_run_id` is set, the card polls `GET /matches/{id}` every
  2 seconds. That call also makes the backend mark a run whose process has died as failed
  (interrupted), so polling always ends. Next to the button it shows "Run N: <stage>" linking to the
  run when the run is for this resume, or "A match is running for <other resume's filename> (run N:
  <stage>)" otherwise. When the polled run is no longer queued or running, the day list is
  refreshed once.
- **Day list.** Match days newest first. Each day has its date, "N new today" (jobs first matched
  for this resume that day) and, when the day has an `ok` run, a "see them" link to that day's
  result run with `?view=new`. Under it, one row per run, each linking to the run page:
  - start time (local hours and minutes);
  - reason badge (manual or config change) and status badge;
  - for `ok` runs, "A n · B n · C n · n new in run"; for active runs, the current stage;
  - a "day's result" badge on the day's latest `ok` run;
  - the config hash (first 8 characters, full hash on hover) and the duration.
- With no runs yet, a one-line note explains what a run does.

## Functions and classes

### `Uploader()`
- **What it does:** the drop box, hidden file input (`.pdf,.txt,.md`) and test checkbox. Calls
  `uploadResume(file, isTest)`.
- **Side effects:** on success invalidates `['resumes']`, puts the new profile in the cache under
  `['resume', id]`, and navigates to `/resumes/:id`.

### `ResumeList({activeId})`
- **What it does:** the sidebar list described above.

### `Profile({id})`
- **What it does:** loads one resume and renders either the "not extracted" view or the full
  profile with all cards.

### `TestToggle({p})`
- **What it does:** a small button ("Test resume · mark as real" / "Real resume · mark as test")
  that sends `PATCH /resumes/{id}`, updates the cached profile and refreshes the list.

### `ExtractButton({p})`
- **What it does:** starts extraction. Large blue "Extract content" the first time, small
  "Re-extract" afterwards; "Extracting… about 20–30 seconds" while busy.
- **Side effects:** refreshes the list as the request starts (so it shows "extracting"), and when
  it ends stores the returned profile and refreshes both queries. Errors show under the button.

### `Matches({resumeId})`
- **What it does:** the Matches card described above.

### `Inferred`, `Computed`, `Skills`, `ExperienceCard`, `EducationCard`, `ListCard`
- **What they do:** the profile cards. `ListCard` is a generic list card (head, right-aligned meta,
  body) used for the smaller sections and returns nothing for an empty list.

### `label(s)`
- **What it does:** replaces `_` with spaces in enum values (`used_in_experience` → "used in
  experience").

### `Resumes()` (default export)
- **What it does:** the two-column layout; reads `:id` from the route.

## Data in and out

- Writes to the backend: uploads, extractions, the test flag, match runs.
- Shows personal data from the uploaded resume (name, contact details). The data stays in the local
  database and `data/resumes/`.

## Gotchas and limits

- The Matches card is also shown when the last extraction failed but an earlier result exists; the
  backend refuses to start a run unless the resume's status is `ok` (409).
- `GET /resumes/{id}/matches` returns `active_run_id` for any resume, which is why the button is
  disabled while another resume's run is in progress.
