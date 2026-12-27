# Page data map: where every page gets its data

This guide shows each page of the admin console with numbered boxes, and says where the data in
each box comes from. Screenshots were taken on 2026-12-27, so the numbers in them will be out of
date; the sources change only when the code does.

For the same guide as one web page, open [index.html](index.html) in a browser.

## The short version

The browser never opens the database or the files itself. It asks the backend, and the backend
reads them:

```
Browser  →  backend API  →  data/jobhunt.db        almost everything
                         →  folders inside data/   live progress, original files
                         →  settings files         config.yaml, scoring.yaml, .env
```

**Live scrape is the only page that runs mostly on files.** Job detail and Resumes use files only
for the originals you open or download. Every other page is mostly or entirely the database.

## Box colours

| Colour | Source | Where |
|---|---|---|
| 🔵 Blue | Database | `data/jobhunt.db` |
| 🟠 Orange | Files | folders inside `data/` |
| 🟢 Green | Settings | `config.yaml`, `scoring.yaml`, `.env` |
| 🟣 Purple | Your browser | saved on your own device |
| 🩷 Pink | Outside service | Gemini |

The colour shows the main source; the table under each image lists the others. Long lists are
shortened in the screenshots. Areas without a box are mostly buttons, filters and headings.

## Example: one job, from scrape to screen

1. While a company is being scraped, its progress is written to `data/scrape/live/run_<id>.json`.
   The **Live scrape** page shows it.
2. When the company finishes, its jobs are saved in table `jobs`. The **Jobs** page shows them.
3. The original page and raw data go into `data/jobs/<company>/<job id>/`. You see them under
   **Stored files** on the **Job detail** page.
4. The company's result and time are saved in table `company_runs`. **Scrape health** shows them.
5. When you match a resume, the job's score is saved in table `match_results`. **Match results**
   shows it.

## Pages

1. [Jobs](#1-jobs)
2. [Job detail](#2-job-detail)
3. [Analytics](#3-analytics)
4. [Companies](#4-companies)
5. [Live scrape](#5-live-scrape)
6. [Scrape health](#6-scrape-health)
7. [Resumes](#7-resumes)
8. [Match results](#8-match-results)

---

### 1. Jobs

Everything in the list, the filters and the counts comes from the database. The screenshot shows a search for "python". Boxes 1 and 2 are in the header, so they appear on every page.

* **Address:** `/`
* **Backend calls:** `GET /jobs`, `GET /jobs/facets`, `GET /export`; the header uses `GET /health` and `GET /scrape`

![Jobs page with numbered boxes](images/1-jobs.png)

| Box | What you see | Kind | Where it comes from |
|---|---|---|---|
| 1 | Job and company counts (on every page) | 🔵 Database | Tables `jobs`, `companies` |
| 2 | Blue dot: a scrape is running (on every page) | 🔵 Database | Table `scrape_runs`, plus a check that the scrape process is alive |
| 3 | "Match my profile" filter | 🟢 Settings | `config.yaml`, section `filters` |
| 4 | Filter values and their counts | 🔵 Database | Table `jobs` |
| 5 | Search | 🔵 Database | `jobs_fts`, the search index inside `jobhunt.db` |
| 6 | "New since your last visit" | 🟣 Browser | Your last visit time is kept in your browser. The count comes from table `jobs` |
| 7 | Number of matching jobs | 🔵 Database | Table `jobs` |
| 8 | Export CSV | 🔵 Database | Table `jobs`. Built on click, not a stored file |
| 9 | Job rows: title, company, location, dates, snippet | 🔵 Database | Table `jobs` (the text snippet comes from `jobs_fts`) |

---

### 2. Job detail

The text you read comes from the database. Only the **Stored files** box reads the disk: those are the originals saved when the job was scraped.

* **Address:** `/jobs/<id>`
* **Backend calls:** `GET /jobs/{id}`, `GET /jobs/{id}/history`, `GET /jobs/{id}/files/{name}`

![Job detail page with numbered boxes](images/2-job-detail.png)

| Box | What you see | Kind | Where it comes from |
|---|---|---|---|
| 1 | Title, company, location, apply link | 🔵 Database | Table `jobs` |
| 2 | Job facts: dates, place, experience, salary | 🔵 Database | Table `jobs` |
| 3 | Description | 🔵 Database | Table `jobs`, column `description_html` (or `description_text`) |
| 4 | Stored files | 🟠 Files | `data/jobs/<company>/<job id>/`. Files under `attachments/` come from `data/attachments/` |
| 5 | Source ID, first and last seen, careers link | 🔵 Database | Tables `jobs`, `companies` |
| 6 | History | 🔵 Database | Table `job_events` |

---

### 3. Analytics

Nothing on this page is stored ready-made. The backend reads the open jobs from the database and works out the charts when you open the page. The note under **Company coverage** says "500 companies", but that is fixed text; the counts below it are live.

* **Address:** `/analytics`
* **Backend calls:** `GET /analytics`

![Analytics page with numbered boxes](images/3-analytics.png)

| Box | What you see | Kind | Where it comes from |
|---|---|---|---|
| 1 | Time of the last scrape | 🔵 Database | Table `companies`, column `last_run_at` |
| 2 | Totals | 🔵 Database | Table `jobs` |
| 3 | Company coverage | 🔵 Database | Table `companies`, column `status` |
| 4 | Jobs by skill category | 🔵 Database | Table `jobs` (title, department), sorted into groups by rules in the code |
| 5 | Company concentration | 🔵 Database | Table `jobs` |
| 6 | Seniority | 🔵 Database | Table `jobs` (experience, title, then description) |
| 7 | Posted date | 🔵 Database | Table `jobs`, column `posted_date` |

---

### 4. Companies

Mostly database. The scrape queue line (box 3) is the exception: it is worked out from settings, the database and two small files. One company and one run are expanded here to show where their errors come from.

* **Address:** `/companies`
* **Backend calls:** `GET /companies`, `GET /companies/{id}`, `GET /runs`, `GET /runs/{id}`, `GET /schedule`, `GET /scrape`

![Companies page with numbered boxes](images/4-companies.png)

| Box | What you see | Kind | Where it comes from |
|---|---|---|---|
| 1 | Totals | 🔵 Database | Tables `companies`, `jobs` |
| 2 | Is a scrape running? | 🔵 Database | Table `scrape_runs`, plus a check that the process is alive |
| 3 | Scrape queue | 🟢 Settings | Hours: `config.yaml`. On/off: `.env`. What's left: tables `companies`, `company_runs`. Held back: also `adapters/paused.yaml` and `data/scrape/host_cooldowns.json` |
| 4 | Status counts | 🔵 Database | Table `companies`, column `status` |
| 5 | Company list | 🔵 Database | Table `companies`. Active jobs are counted from table `jobs` |
| 6 | Expanded company | 🔵 Database | Table `companies`. Recent errors: table `run_errors` |
| 7 | Recent runs | 🔵 Database | Table `scrape_runs` |
| 8 | Expanded run: its errors | 🔵 Database | Table `run_errors` |

---

### 5. Live scrape

**The only page that runs mostly on files.** While a scrape runs, the scraper rewrites one JSON file every second and this page asks for it every 2 seconds. The run itself (number, status, start time) is a database row.

* **Address:** `/scrape`
* **Backend calls:** `GET /scrape/live`, `GET /runs`

![Live scrape page with numbered boxes](images/5-live-scrape.png)

| Box | What you see | Kind | Where it comes from |
|---|---|---|---|
| 1 | Run number, status, start time | 🔵 Database | Table `scrape_runs` |
| 2 | List of past runs | 🔵 Database | Table `scrape_runs` |
| 3 | Progress bar and counts | 🟠 Files | `data/scrape/live/run_<id>.json` |
| 4 | Jobs from finished companies | 🟠 Files | `data/scrape/live/run_<id>.json` |
| 5 | Process details and heartbeat | 🟠 Files | `data/scrape/live/run_<id>.json` |
| 6 | In progress now | 🟠 Files | `data/scrape/live/run_<id>.json`, rewritten every second |
| 7 | Finished companies | 🟠 Files | `data/scrape/live/run_<id>.json`. If that file is missing: `data/scrape/scrape.log` |

---

### 6. Scrape health

This is history, not live progress. It uses the row saved in `company_runs` each time a company finishes, so companies still being scraped are not here yet.

* **Address:** `/scrape-health`
* **Backend calls:** `GET /analytics/scrape`, `GET /scrape`

![Scrape health page with numbered boxes](images/6-scrape-health.png)

| Box | What you see | Kind | Where it comes from |
|---|---|---|---|
| 1 | Which timezone a "day" uses | 🟢 Settings | `config.yaml`, `schedule.timezone` |
| 2 | Scrape running notice | 🔵 Database | Table `scrape_runs` |
| 3 | Latest day's totals | 🔵 Database | Tables `company_runs`, `scrape_runs` |
| 4 | Day by day | 🔵 Database | Tables `company_runs`, `scrape_runs` |
| 5 | Time to scrape one company | 🔵 Database | Table `company_runs`, column `duration_s` |
| 6 | Company verdicts | 🔵 Database | Tables `company_runs`, `companies` |
| 7 | Open jobs without a description | 🔵 Database | Table `jobs`. The Paused column: `backend/jobhunt/adapters/paused.yaml` |

---

### 7. Resumes

The uploaded file stays on disk; everything read from it is kept in one database row. Gemini is called only when a resume is extracted, not when you open the page. Personal text is covered with grey bars.

* **Address:** `/resumes/<id>`
* **Backend calls:** `GET /resumes`, `GET /resumes/{id}`, `GET /resumes/{id}/file`, `GET /resumes/{id}/matches`, `GET /scoring-config`

![Resumes page with numbered boxes](images/7-resumes.png)

| Box | What you see | Kind | Where it comes from |
|---|---|---|---|
| 1 | Upload | 🟠 Files | Saves the file in `data/resumes/` and adds a row to table `resume_profiles` |
| 2 | Resume list | 🔵 Database | Table `resume_profiles` |
| 3 | Original file | 🟠 Files | `data/resumes/` |
| 4 | Re-extract | 🩷 Gemini | Sends the file to Gemini, then saves the answer in table `resume_profiles` |
| 5 | Match history | 🔵 Database | Tables `match_runs`, `match_first_seen` |
| 6 | Find matching jobs | 🟢 Settings | Reads `scoring.yaml`, then scores jobs from `jobhunt.db` using `data/embeddings.db` |
| 7 | Inferred by the model | 🔵 Database | Table `resume_profiles`, column `parsed` |
| 8 | Computed from dates | 🔵 Database | Table `resume_profiles`, column `computed` |
| 9 | Summary, experience, skills, education and the rest | 🔵 Database | Table `resume_profiles`, column `parsed` |

---

### 8. Match results

Scores are saved when the match runs, so opening this page doesn't score anything again. Job titles and locations are read from the current `jobs` row.

* **Address:** `/resumes/<id>/matches/<run>`
* **Backend calls:** `GET /matches/{run}`, `GET /matches/{run}/results`, `GET /resumes/{id}/new`

![Match results page with numbered boxes](images/8-match-results.png)

| Box | What you see | Kind | Where it comes from |
|---|---|---|---|
| 1 | Run number, date and status | 🔵 Database | Table `match_runs` |
| 2 | Run totals | 🔵 Database | Table `match_runs` |
| 3 | Scoring settings used | 🔵 Database | Table `match_configs`. A copy of `scoring.yaml` is saved with the run. "Not the current config" means `scoring.yaml` has changed since |
| 4 | "New today" list | 🔵 Database | Table `match_first_seen` |
| 5 | Download CSV | 🔵 Database | Built on click from `match_results` and `jobs` |
| 6 | Results: scores, tier and skills | 🔵 Database | Table `match_results`. Job title, company and location: table `jobs` |

---

## Which table holds what

All of these are in `data/jobhunt.db`. [Database design](../database-design.md) lists every column.

| Table | One row is | Pages |
|---|---|---|
| `jobs` | One job posting, open or closed | Every page, through the header count |
| `jobs_fts` | The search index for `jobs` | Jobs |
| `job_events` | One change to a job: opened, edited, closed or reopened | Job detail |
| `companies` | One company, its platform and its latest status | Every page, through the header count |
| `scrape_runs` | One scrape run and its totals | Live scrape, Companies, Scrape health |
| `company_runs` | One company's result in one run | Scrape health, Companies (queue) |
| `run_errors` | One error in a run | Companies |
| `resume_profiles` | One uploaded resume and what was read from it | Resumes |
| `match_runs` | One scoring of the open jobs against a resume | Resumes, Match results |
| `match_configs` | A saved copy of `scoring.yaml` used by a run | Match results |
| `match_results` | One job's score in one match run | Match results |
| `match_first_seen` | The first time a job matched a resume | Resumes, Match results |

## Which folder holds what

| Path | What it holds | Used by a page? | If it is missing |
|---|---|---|---|
| `data/jobs/` | Original page, raw data and description for each job | Job detail, Stored files | The job still shows; its files don't |
| `data/attachments/` | PDFs and other files linked from jobs | Job detail, Stored files | Those files can't be opened |
| `data/resumes/` | Uploaded resumes | Resumes, original file | The parsed resume still shows; the file can't be opened or extracted again |
| `data/scrape/live/` | One progress file per run | Live scrape | Finished companies are rebuilt from `data/scrape/scrape.log` where possible |
| `data/scrape/host_cooldowns.json` | Sites to leave alone for a while | Companies, queue line | The scraper forgets current cool-downs |
| `data/embeddings.db` | Saved text vectors for matching | Only when a match runs | Rebuilt by the next match, which takes longer |
| `data/cache/` | Saved web responses for the scraper | No | The scraper fetches pages again |

[Cache and storage](../cache-and-storage.md) explains these folders in detail.

## Settings files

| File | What it changes on screen |
|---|---|
| `config.yaml` | "Match my profile" on Jobs, scrape hours on Companies, the timezone on Scrape health |
| `scoring.yaml` | How a new match is scored. Old runs keep their own saved copy |
| `.env` | Whether scheduled scraping is on |
| `backend/jobhunt/adapters/paused.yaml` | Companies held back on Companies, and the Paused column on Scrape health |
