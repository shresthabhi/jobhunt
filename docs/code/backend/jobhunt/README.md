# `backend/jobhunt/`: the Python package

This is the whole backend. It discovers which job platform (ATS: applicant tracking system, the software companies use to post jobs) each of ~740 companies uses, runs one *adapter* per platform to fetch their postings, normalises them into one `Job` shape, stores them in SQLite (`data/jobhunt.db`) and in per-job folders (`data/jobs/…`), and serves them through a FastAPI web API. A separate downstream service (user onboarding and resume matching) reads jobs through the change feed `GET /feed/jobs`.

## Modules and folders

| file / folder | what it is |
|---|---|
| [\_\_init\_\_.py](__init__.md) | Marks `jobhunt` as a package; no code. |
| [settings.py](settings.md) | Runtime settings from `JOBHUNT_*` environment variables / `.env`, plus `config.yaml` reading. |
| [db.py](db.md) | Database engine and sessions; SQLite tuned with WAL and a busy timeout. |
| [models.py](models.md) | The database tables (companies, jobs, scrape_runs, company_runs, run_errors, new_job_events, resume_profiles, and the job-matching tables match_configs, match_runs, match_results, match_first_seen). |
| [schemas.py](schemas.md) | Shapes of the JSON the API sends and accepts. |
| [util.py](util.md) | `utcnow()` and `slugify()`. |
| [main.py](main.md) | The FastAPI app: routers, CORS, start/stop of the scheduler tick, `/health`. |
| [seed.py](seed.md) | Loads the input company CSV into `companies` (idempotent). |
| [discover.py](discover.md) | Phase 1: visits each careers site and works out which job platform it uses. |
| [scrape.py](scrape.md) | Runs a scrape: adapter per company, save jobs, checkpoint, reports; `--resume` support. |
| [checkpoint.py](checkpoint.md) | Run lifecycle and per-company checkpoints; detects dead runs so they can be resumed. |
| [storage.py](storage.md) | Upserts a company's jobs, writes job folders, closes vanished jobs safely, stamps `updated_at`. |
| [reports.py](reports.md) | Writes the new-jobs CSV and the adapter coverage CSV after a run. |
| [live.py](live.md) | Live progress snapshot of a running scrape (and rebuilding old runs from the log). |
| [run_history.py](run_history.md) | Builds and back-fills `company_runs` history rows. |
| [planner.py](planner.md) | Decides which companies the scheduler scrapes next, in which order and lane. |
| [batching.py](batching.md) | Splits companies into N batches spread across platforms (`--batch I/N`). |
| [classify.py](classify.md) | Rule-based job category and seniority level for analytics. |
| [manual_import.py](manual_import.md) | Imports Darwinbox jobs from HAR/JSON files saved in the user's own browser. |
| [adapters/](adapters/README.md) | One adapter per job platform (Greenhouse, Lever, Workday, Darwinbox, …), the registry that picks one, and shared normalisation. |
| [resume/](resume/README.md) | Reading a resume: the parsed-resume schema (facts + inferred), the one LLM call that fills it, and the years computed in Python from its dates. |
| [matching/](matching/README.md) | Job matching: scores every active job against one resume without an LLM (config in `scoring.yaml`, vectors in `data/embeddings.db`), run as a child process; results in the `match_*` tables. |
| [api/](api/README.md) | FastAPI routers (jobs, feed, admin, analytics, scrape health, resumes, matches) plus the scrape launcher and the one-minute scheduler. |
| [crawl/](crawl/README.md) | The polite HTTP client (robots.txt, per-site rate limit, disk cache, retries), host cooldowns, per-company progress, and HTTP recording for tests. |
| [discovery/](discovery/README.md) | Helpers for `discover.py`: browser visits, platform detection from URLs, API probes, "does this JSON look like a job list?". |
| [tools/](tools/README.md) | One-off command-line tools: inspect a site, re-time old runs from the log. |

## Life of a scrape run

1. **Start.** A person runs `make scrape`, or the API starts one: [api/scheduler.py](api/scheduler.md) ticks every minute, asks [planner.py](planner.md) for the next chunk of companies per lane, and [api/launcher.py](api/launcher.md) spawns `python -m jobhunt.scrape …` as a separate process. The same tick also resumes dead runs (`launcher.recover`).
2. **Plan the run.** [scrape.py](scrape.md) selects the companies and calls [checkpoint.py](checkpoint.md) `create_run`, which stores the planned company ids, options, pid and host (or `claim` when resuming, which keeps only the unfinished companies). A heartbeat is written every 30 s, and [live.py](live.md) writes a progress snapshot every second.
3. **Pick an adapter.** For each company (8 at a time by default), [adapters/runner.py](adapters/runner.md) builds a `CompanyRef` (database row + overrides) and [adapters/registry.py](adapters/registry.md) returns the first adapter that can handle it.
4. **Fetch politely.** The adapter fetches the job list (and details) through the shared `PoliteClient` in [crawl/polite.py](crawl/polite.md): robots.txt, a per-site delay, an on-disk cache, retries. Hosts that answer 429/503 get a cooldown in [crawl/cooldowns.py](crawl/cooldowns.md).
5. **Normalise.** Each posting is turned into a `Job` by the adapter and cleaned by `finalize_job` in [adapters/base.py](adapters/base.md); linked JD files are downloaded.
6. **Store.** [storage.py](storage.md) `persist_company` upserts the jobs, writes `data/jobs/{slug}/{job}/`, closes vanished jobs only after a complete fetch, records `new_job_events`, and stamps `updated_at` (which drives [api/feed.py](api/feed.md)).
7. **Checkpoint.** [checkpoint.py](checkpoint.md) `record_company` commits the company's `company_runs` row, its status, the run totals and any error. From now on a resume will skip it.
8. **Close and report.** When every company is done, `scrape.finish_run` marks the run `done`, [run_history.py](run_history.md) back-fills any older runs, and [reports.py](reports.md) writes `new_jobs/run_{id}.csv` and `adapter_coverage.csv`. If the process stopped part-way instead, the run is `interrupted` and step 1's recovery tick resumes it.
