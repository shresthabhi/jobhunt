# jobhunt: Next Brainstorming Sessions

* **Author:** abhinav_github
* **Date:** 2026-12-08
* **Builds on:** [concepts_brief.md](concepts_brief.md) and the follow-up discussion of 2026-12-07/08

## Why this file exists

`concepts_brief.md` answered the seven broad questions: speed, hosting, Postgres, matching, separation, scale and modularity. It also left decisions open, and the discussion afterwards found three places where the brief was wrong or incomplete:

* **Detail pages: the database check exists only for Workday.** Workday already skips detail requests for jobs whose description is stored (`known_ids`, built at `scrape.py:100-115`, checked at `adapters/workday.py:352`). The other 14 adapters that fetch detail pages rely only on the 72-hour HTTP cache.
* **Scheduled scrapes cache listing pages for 1 hour, not 12.** The scheduler uses `--cache-ttl 3600` (`scrape.py:362`). The 12 hours is only the default inside `PoliteClient`.
* **`scrape.countries` is scraping configuration, not personal configuration.** Adapters read only the `scrape:` section. Your personal `filters:` are applied only in `api/query.py:262` when the frontend sends `profile=true`.

Each section below is one brainstorming session, sized to finish in a single `/egm:egm-brainstorm` run. They're listed in the order they unblock each other.

**How to start one:** run `/egm:egm-brainstorm`, name the session (for example "Session 2: Detail-fetch and cache policy"), and point it at this file and `concepts_brief.md`.

---

## Dependency order at a glance

| # | Session | Blocks | Type |
|---|---|---|---|
| 1 | Jobs page speed: sort and list query | Nothing; can be implemented right after | Small product decision, then code |
| 2 | Detail-fetch and cache policy | Disk plan (session 3) | Design |
| 3 | Server layout and process split | Going live; more than 1 API worker | Design |
| 4 | Configuration boundaries | Portal user preferences (session 7) | Design, small |
| 5 | Scraper → portal feed contract | Extraction worker (session 6) | Design |
| 6 | Extraction schema and field ownership | LLM backfill; any scoring model | Product and data design |
| 7 | Portal data model, accounts and resume storage | First portal user | Design |
| 8 | Normalisation vocabularies (skills, titles, locations) | Useful scoring | Build-vs-borrow decision |
| 9 | Feedback log and evaluation, without a model yet | Ever knowing whether the scoring model works | Design |
| 10 | Readiness numbers and load test | Saying "ready for 100/200/500 users" | Measurement plan |

Sessions 1, 2 and 4 involve only the scraper side and can run in any order. Sessions 5 → 6 → 8 → 9 form one chain.

---

## Session 1: Jobs page speed (sort and list query)

**Problem.** The Jobs page takes 4–5 seconds on first open. The likely causes are in the code:

* The list query loads full rows, descriptions included (`api/query.py:180`).
* The sort starts with `posted_date IS NULL`, which no index can serve (`api/query.py:285`).
* `/jobs/facets` runs six full GROUP BY queries on every load (`api/jobs.py:63-77`).
* The "new since last visit" badge repeats the full query.

**Already decided.**

* Add a never-empty sort column with an index on it.
* Your proposal: `sort_date = COALESCE(posted_date, date(first_seen_at))`, as a VIRTUAL generated column (SQLite 3.51 supports it), indexed on `(is_active, sort_date, id)`.

**Open questions.**

1. Should undated jobs (9,493 of 62,453, about 15%) sort by first-seen date, or stay last? If by first-seen, how does the UI label them: "first seen 8 Dec" or "posted 8 Dec"?
2. The first-scrape bump: all undated jobs from the November backfill share nearly the same first-seen date. Is that clump acceptable?
3. How long can facet counts be out of date? Options: recompute after each scrape, or a 5–10 minute cache.
4. For broad filters, can the total read "1,000+" instead of an exact count?
5. What's the target? For example, first load under 1 second on the laptop, measured how?

**Inputs.** `api/query.py`, `api/jobs.py`, `frontend/src/pages/Jobs.tsx`, `models.py:62-77`, `EXPLAIN QUERY PLAN` output from the real database.

**Output.** A short decision list, then implementation. This one probably doesn't need a full Goldfish review.

---

## Session 2: Detail-fetch and cache policy

**Problem.** Fourteen adapters request detail pages every run, even when the database already has the description. Their only protection is the 72-hour HTTP cache. That cache stores whole response bodies and never deletes expired files, which is why `data/cache` is 5.5 GB. `data/jobs` keeps another 4.1 GB of raw per-job copies.

The 14 adapters: `phenom`, `smartrecruiters`, `eightfold`, `oracle_hcm`, `successfactors`, `darwinbox`, `workable`, `zoho_recruit`, `peoplestrong`, `ripplehire`, `pyjamahr`, `custom_json`, `html_cards`, `generic_browser`.

**Starting idea (from discussion).**

* Move the "skip if the description is already stored" check from `workday.py` into shared adapter code, so all 15 detail-fetching adapters use it.
* Add a refresh rule, so edited descriptions don't stay out of date forever.
* Keep the HTTP cache only as a short crash buffer for listing pages.
* Store ETag/Last-Modified as a small database row instead of keeping whole pages.

**Open questions.**

1. Refresh rule: refetch when listing fields change (title, location, posted date)? After N days? Both? What is N?
2. Can every adapter's listing tell you whether the job changed? Some listings carry almost no fields.
3. Does a shared skip check fit adapters whose job IDs are unstable (HTML cards, browser-scraped pages)?
4. Listing cache: keep 1 hour, shorten, or drop? What does crash-resume actually reuse today, given `checkpoint.py` already resumes per company?
5. Is an ETag table worth building? First check how many of your sites send stable ETags. Workday's listing is a POST, so ETags never apply to it.
6. Raw data in `data/jobs`: keep none, keep compressed copies for N days, or keep only for jobs that failed to parse? Do test fixtures cover the replay need instead?
7. How do you measure success: detail requests per run, 429s per run, and cache size, before and after?

**Risks to stress-test.**

* Skipping known jobs could hide changes companies make to descriptions.
* A shared check in base code moves logic out of adapters. That suits most platforms, but some may need their own behavior.

**Inputs.** `scrape.py:100-115`, `adapters/base.py:32-44`, `adapters/workday.py:330-390`, `crawl/polite.py:198-360`, `storage.py:95-150`, `checkpoint.py`.

**Output.** A detail-fetch policy, a cache policy and a raw-data retention rule, with expected disk use.

---

## Session 3: Server layout and process split

**Problem.** Today one uvicorn process serves the API *and* runs the scheduler, with running scrapes tracked in module memory (`main.py:20-24`, `api/launcher.py:36-37`). Chromium has no memory limits. Docker's 64 MB `/dev/shm` default is a known crash cause. Ports 8000 and 5180 are open to the internet. Migrations run automatically at container start. All of this has to fit on 4 GB RAM and 40 GB disk.

**Already decided.**

* One Hetzner server.
* Caddy in front, serving the built frontend.
* SQLite stays.
* Separate containers with memory limits.

**Open questions.**

1. How does the API ask the scheduler to start or cancel a scrape once they're separate processes? Options: a command row in the database, a small HTTP endpoint on the scheduler, or a signal.
2. Who owns "is a scrape running?": the database or the scheduler process? What happens after a crash or deploy, given that the container hostname changes and liveness falls back to a 180-second heartbeat (`checkpoint.py`)?
3. The scrape window is 09:00–18:00 America/New_York (`config.yaml`), which suits a laptop in the US. What window suits a server scraping Indian job boards, given that the portal's busy hours are probably Indian daytime?
4. Chromium lifecycle: one browser per batch or per run? Which lane may use it? How many pages at once?
5. Memory limits for each container, and which container Linux should kill first if memory runs out.
6. Deploy procedure: back up, migrate manually, restart. How do you roll back?
7. Backups: what's backed up (database, config, resumes later), where (Hetzner Storage Box via restic), and how often? When do you test a restore?
8. Monitoring for one person: what alerts you when a scrape lane dies or the disk hits 80%?

**Inputs.** `docker-compose.yml`, `backend/Dockerfile`, `frontend/Dockerfile`, `main.py`, `api/scheduler.py`, `api/launcher.py`, `checkpoint.py`, `adapters/generic_browser.py`, `config.yaml`.

**Output.** A target layout (containers, ports, limits), a deploy-and-backup runbook, and the order of changes.

---

## Session 4: Configuration boundaries

**Problem.** `config.yaml` mixes three kinds of setting:

| Section | Purpose |
|---|---|
| `scrape:`, `crawl:` | What and how to scrape |
| `schedule:` | When to scrape |
| `filters:` | Your personal job preferences |

Five adapters open the file themselves to read `scrape.countries`. That's correct today, since the backend is India-only, but the dependency is hidden. `_profile_clauses` (`api/query.py:141`) applies one global set of personal filters, which won't work for portal users.

**Open questions.**

1. Should `filters:` move out of `config.yaml` into a "my preferences" record? It would become your user row in the portal later.
2. Should adapters receive settings as arguments from the runner, instead of reading the file? How much code does that touch?
3. Which settings will change per environment (laptop vs server)? Should those be environment variables instead?
4. When the portal later goes beyond India, is coverage one global country list, or per company?

**Inputs.** `config.yaml`, `settings.py`, `api/query.py:141-171`, the five adapters listed in the brief.

**Output.** A settings map: which setting lives where, who reads it, and how it reaches the code.

---

## Session 5: Scraper → portal feed contract

**Problem.** The portal reads jobs through `/feed/jobs` (`api/feed.py`). The feed has five problems:

* It reuses the UI's `JobSummary` schema.
* It has no authentication.
* It reads descriptions even with `include_description=false`.
* Its order relies on SQLite's single writer.
* Jobs at companies that keep failing to scrape stay "active" forever.

**Open questions.**

1. What fields does the portal actually need? Should `FeedItem` have its own versioned schema?
2. How does the portal authenticate to the feed? A shared secret on localhost may be enough.
3. Freshness rule: after how many days without being seen (`last_seen_at`) should the portal treat a job as probably closed, even if the scraper never confirmed it?
4. Does the portal read the feed over HTTP, or open `jobs.db` read-only? Each has a different failure mode.
5. If you move to Postgres later, how does the feed keep its ordering guarantee (a sequence column or an outbox table)?

**Inputs.** `api/feed.py`, `schemas.py`, `storage.py:255-261`, `models.py:118-125`.

**Output.** A written feed contract (fields, ordering, auth, freshness) that the portal can be built against.

---

## Session 6: Extraction schema and field ownership

**Problem.** The LLM will read each job and each resume once to produce structured fields. The schema decides what every later scoring model can see, and the job backfill (about 90–170 million input tokens, estimated) is paid for per schema version. Several fields already exist from the scraper and may conflict: experience years, workplace type, salary, location, department. `classify.py` computes category and level only when a request is served.

**Already decided.**

* An LLM runs once per job and once per resume.
* Resumes are kept.
* Scoring comes later.

**Open questions.**

1. The field list for jobs and for resumes. Which fields are required, and which are optional?
2. For each field: does the LLM value or the scraper value win? What happens when they disagree?
3. What text is sent to the LLM: description text only, or with listing fields? How is that input hashed, so a markup-only change doesn't trigger a new extraction?
4. Model choice and the cost cap. Backfill all 62k jobs, or only active India jobs?
5. Versioning: when the schema changes, do you re-extract everything, or only jobs still active?
6. How do you check extraction quality before the backfill? For example, hand-check 50 jobs.

**Inputs.** `models.py:85-120`, `classify.py`, `storage.py:68-70` (`content_hash`), sample job descriptions from several platforms.

**Output.** Extraction schema v1, a field-ownership table, and a backfill plan with a cost estimate.

---

## Session 7: Portal data model, accounts and resume storage

**Problem.** The portal will hold resumes, which are personal data. You decided:

* login and account deletion are built before go-live,
* resumes are kept.

The reviewers' condition: ownership columns and delete cascades must be there from the first migration.

**Open questions.**

1. Tables and ownership: which tables carry `user_id`, and what is deleted when a user is deleted?
2. Resume storage: where (outside `data/jobs`), what encryption at rest, and whether resumes go into backups.
3. Retention: how long do you keep a resume after a user stops using the portal?
4. Login method: magic link, Google sign-in, or password? How does admin access differ from user access?
5. Portal database: its own SQLite file (current recommendation), or Postgres from day one because users write often?
6. Rate limits on login, upload and extraction requests.

**Inputs.** The data model proposed in `concepts_brief.md` (Q4), and the session 5 and 6 outputs.

**Output.** A portal schema v1, an auth decision, a resume storage and retention policy, and a go-live checklist.

---

## Session 8: Normalisation vocabularies

**Problem.** Skills, titles and locations come in many spellings ("Bangalore"/"Bengaluru", "ReactJS"/"React.js", "SDE II"/"Software Engineer 2"). Without a shared vocabulary, rules and clustering compare strings that mean the same thing as if they were different. The brief named the skill list as the main ongoing maintenance cost.

**Open questions.**

1. Build your own vocabulary, borrow a public taxonomy, or let the LLM map onto a fixed list you supply? What does each cost to keep up?
2. How fine-grained should skills be? ("Python" vs "Django" vs "FastAPI")
3. Title taxonomy: role family plus seniority level? How does it fit with what `classify.py` already does?
4. Location canonicalisation for India: city, state, metro area, remote.
5. How are vocabulary versions tracked, and what re-runs when the vocabulary changes?

**Inputs.** `classify.py`, the session 6 schema, a sample of real titles and skills from the database.

**Output.** A vocabulary approach and a first-version scope.

---

## Session 9: Feedback log and evaluation (without choosing the model)

**Problem.** You plan rules plus an unsupervised ML model, possibly with embeddings, and that comes later. But an unsupervised model has no built-in measure of being right. Without labels you can't tell whether a change made suggestions better or worse. And feedback can't be collected after the fact, so the log has to exist from the first user.

**Open questions.**

1. Which user actions to log: viewed, saved, applied, dismissed, hidden, "not relevant" with a reason?
2. Who makes the first labelled set (200–500 resume–job pairs), and how? You, a few friends, or LLM-assisted with a human check?
3. What does "good suggestions" mean in numbers? Share of the top 10 marked relevant, apply rate, or something else?
4. How do you compare two scoring versions fairly? Offline against the labelled set first, then a small live test?
5. If you use embeddings: which model, where it runs (CPU on the server), and how it's stored. About 88 MB for 62k jobs at 384 dimensions fits in memory without a vector database.

**Inputs.** Session 6 and 7 outputs, `concepts_brief.md` (Q4 and the evaluation section).

**Output.** A feedback event schema, a labelling plan and evaluation metrics, ready before any model work starts.

---

## Session 10: Readiness numbers and load test

**Problem.** "Ready for 100/200/500 users" has no numbers behind it. The brief estimates that traffic isn't the limit, but nothing has been measured.

**Open questions.**

1. Define "active user": daily or weekly? How many page views and uploads per active user per day?
2. Targets: the 95th-percentile response time for the Jobs list and for match results. What's the maximum tolerable time for a resume to get its first matches?
3. How to load-test on the real server while scraping runs (the realistic worst case), and with which tool?
4. Which numbers to record continuously: request timing, memory per container, disk, LLM spend.

**Inputs.** Session 3 output, and the timing middleware from the brief's ranked fixes (item 6).

**Output.** A readiness definition per tier and a repeatable load-test script.

---

## Not a brainstorm, just a check to keep running

* **Postgres triggers** (from `concepts_brief.md` Q3): watch for SQLite write waits approaching `busy_timeout`, users writing to the same database as the scraper, or a second server. When one fires, open a Postgres migration session.
* **Docs drift:**
  * the README company count (~500) against the real 738
  * the system-design job count (42.5k) against the real 62k
  * the documented disk use against the real 11 GB

  Update these when session 2 or 3 lands.
