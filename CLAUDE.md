# jobhunt: notes for Claude

## Design work with EGM (`/egm:egm-brainstorm`, `/egm:egm-draft`, `/egm:egm-review`)

EGM artifact directory: docs/egm-workspace

Never write brainstorm briefs, design drafts or review reports to the repository root.

### While a skill is running

All EGM working files go in `docs/egm-workspace/`, which is git-ignored:
* `concepts_brief.md`
* `design_draft.md`
* review stage reports
* `goldfish_review_report.md`
* `consolidated_review_report.md`

### When a skill finishes, file its output

| Output | Final location | Also update |
|---|---|---|
| Brainstorm brief (`concepts_brief.md`), plus any follow-up backlog | `docs/brainstorms/<YYYY-MM-DD>-<slug>/concepts_brief.md` (and e.g. `brainstorm_backlog.md` beside it) | a row in `docs/brainstorms/README.md` |
| Final design document (`egm-draft` Step 6) | `docs/designs/<slug>.md`. When `egm-draft` asks where to save, the target directory is `docs/designs/` | a row in `docs/designs/README.md` |
| Review reports (`egm-review`) | `docs/designs/reviews/<slug>/`, one folder per design | the design's status line links to the latest report |
| Superseded drafts | delete them; keep a copy in `docs/designs/drafts/` only if the author asks | — |

`<slug>` is the design's file name without `.md`, for example `scraper-hetzner-readiness`. A brainstorm folder uses the date it started plus a short topic, for example `2026-12-07-hosting-and-matching`.

### Review report names in `docs/designs/reviews/<slug>/`

| Stage | File name |
|---|---|
| 5 | `stage5-zoom-out.md` |
| 6 | `stage6-comprehension.md` |
| 7 | `stage7-critic.md` (add `-round<N>` for a re-run) |
| 8 | `stage8-intermediate-zoom-out.md` |
| 9 | `stage9-implementation-readiness-round<N>.md` |
| egm-resolve output (`goldfish_review_report.md`) | `resolution-report.md` |
| Uninterrupted mode | `consolidated-report.md` |

### After moving files

* Fix the relative links in every moved file, and in any file that links to one.
* Leave `docs/egm-workspace/` empty.
* Example of the finished layout:
  * `docs/brainstorms/2026-12-07-hosting-and-matching/`
  * `docs/designs/scraper-hetzner-readiness.md`
  * `docs/designs/reviews/scraper-hetzner-readiness/`
