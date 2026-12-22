# `backend/jobhunt/api/`

The HTTP API (built with FastAPI, a Python web framework) plus the code that launches and schedules scrapes from inside the API process. [main.py](../main.md) mounts the routers below and starts the scheduler.

Two audiences use it:

- **The admin console** (the React frontend): browse and search jobs, inspect companies and runs, start/resume/cancel scrapes, see analytics and scrape health.
- **The resume page** of the console: start a job-matching run for a resume and browse its scored jobs ([matches.py](matches.md)).
- **Downstream services** (the planned onboarding / resume-matching service): read jobs incrementally through `GET /feed/jobs`.

| File | Summary |
|---|---|
| [__init__.py](__init__.md) | Empty package marker. |
| [admin.py](admin.md) | `/companies`, `/runs`, `/scrape`, `/scrape/live`, `/runs/{id}/resume`, `/runs/{id}/cancel`, `/schedule`: operate the scraper. |
| [analytics.py](analytics.md) | `GET /analytics`: job-market breakdowns (categories, levels, posting age, concentration) computed on each request. |
| [feed.py](feed.md) | `GET /feed/jobs`: cursor-based change feed ordered by `(updated_at, id)` for downstream services. |
| [jobs.py](jobs.md) | `/jobs` search and detail, stored job files, filter facets, `/export` CSV. Read-only. |
| [launcher.py](launcher.md) | Starts scrapes as child processes, enforces "manual runs alone / one chunk per lane", and recovers, resumes and cancels runs. Not a router. |
| [matches.py](matches.md) | `/scoring-config`, `/resumes/{id}/matches`, `/matches/{run_id}`, `/matches/{run_id}/results`, `/resumes/{id}/new` (each also as `.csv`): start job-matching runs for a resume, read their results and download them as CSV. |
| [query.py](query.md) | Builds the filtered, full-text-searchable job query shared by `/jobs` and `/export`. Not a router. |
| [resumes.py](resumes.md) | `/resumes`: upload a resume file, extract it with the LLM on request, list and read resumes, serve the original file, set the test flag. |
| [scheduler.py](scheduler.md) | One-minute background tick: resume dead scrape runs and mark dead match runs failed, then start the next fast/slow chunk inside the daytime window. Not a router. |
| [scrape_health.py](scrape_health.md) | `GET /analytics/scrape`: day-by-day and company-by-company scrape health. |

## All endpoints at a glance

| Method + path | Module |
|---|---|
| `GET /jobs`, `GET /jobs/facets`, `GET /jobs/{job_pk}`, `GET /jobs/{job_pk}/files/{name}`, `GET /export` | [jobs.py](jobs.md) |
| `GET /feed/jobs` | [feed.py](feed.md) |
| `GET /companies`, `GET /companies/{company_id}` | [admin.py](admin.md) |
| `GET /runs`, `GET /runs/{run_id}`, `POST /runs/{run_id}/resume`, `POST /runs/{run_id}/cancel` | [admin.py](admin.md) |
| `GET /scrape`, `POST /scrape`, `GET /scrape/live` | [admin.py](admin.md) |
| `GET /schedule` | [admin.py](admin.md) |
| `POST /resumes`, `GET /resumes`, `GET /resumes/{profile_id}`, `POST /resumes/{profile_id}/extract`, `GET /resumes/{profile_id}/file`, `PATCH /resumes/{profile_id}` | [resumes.py](resumes.md) |
| `GET /scoring-config`, `POST /resumes/{resume_id}/matches`, `GET /resumes/{resume_id}/matches`, `GET /resumes/{resume_id}/new`, `GET /matches/{run_id}`, `GET /matches/{run_id}/results`, `GET /matches/{run_id}/results.csv`, `GET /resumes/{resume_id}/new.csv` | [matches.py](matches.md) |
| `GET /analytics` | [analytics.py](analytics.md) |
| `GET /analytics/scrape` | [scrape_health.py](scrape_health.md) |
| `GET /health` | defined directly in [main.py](../main.md), not in this folder |
