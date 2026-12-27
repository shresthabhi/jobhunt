# Edge cases to remember

Behaviour that is easy to forget, grouped by workflow. Each item says what happens, why it
matters, and what to do. Most of them have caused a real problem at least once.

---

## Adding companies (workflow 1)

1. **A company is its exact name.** Seed matches CSV rows to companies by `company_name`,
   character for character. Renaming a company in a CSV creates a **second** company; the old
   row, its jobs and its history stay. Removing a row from the CSV deletes nothing.
   *Do:* keep names stable. To rename, change the database row and the CSV together.

2. **Seed overwrites some fields and never others.** `sector`, `technology_focus` and `website`
   are copied from the CSV on every seed, so a blank cell sets them to empty. `careers_url` is
   copied **only when the company has none**, so correcting a careers URL in the CSV later does
   nothing. *Do:* fix a careers URL with an `overrides.yaml` entry (`careers_url:`).

3. **`make seed` reads only `companies.csv`.** The other input files must be passed by path:
   `cd backend && uv run python -m jobhunt.seed ../data/input/companies_extra.csv`.

4. **Many CSV columns are notes only.** `regions`, `careers_url_status`, `auth_required`,
   `response_format`, `pagination`, `fetch_difficulty`, `recommended_fetch_method`,
   `research_status` and `source_url` are not read by any code. Which countries are scraped is
   set once for everyone in `config.yaml` (`scrape.countries`), and only platforms that can
   filter on the server (Workday, Eightfold, Oracle HCM, some custom APIs) use it; the rest fetch
   every country.

5. **Discovery reuses its answer for 7 days.** A company discovered less than a week ago is not
   visited again unless you pass `--refresh` (or `--status X`, which both filters and forces).

6. **A full discovery run rewrites every company's discovery columns** from the cached results,
   including statuses you set by hand. *Do:* use `--input-csv` (implies `--only-selected`) or
   `--only-selected` when you only mean to touch some companies. Hand corrections belong in
   `overrides.yaml`, which discovery never touches.

7. **`companies.status` does not decide whether a company is scheduled; having an adapter
   does.** Tata 1mg was `NO_CAREERS_PAGE` after discovery and was scheduled anyway once an
   override gave it a platform and token. The reverse also holds: a company discovery calls
   `OK` on a platform with no adapter is never scheduled.

8. **`overrides.yaml` and `paused.yaml` are read once per process.** Each scrape or match process
   reads them fresh, but the **API** (planner, `GET /schedule`) keeps the copy it read at
   start-up. A company that only gains an adapter through a new override is not planned until the
   API restarts, and neither is one you just took off the paused list.
   `custom_configs/*.yaml` files, in contrast, are read from disk each time.

9. **Drafted browser configs need a person.** `gen_browser_configs` guesses job links from a
   saved page; it has produced configs pointing at job marketplaces, app stores and other
   companies. Check `list_url` and `job_link_regex`, and whether the site pages its list (see
   item 20).

---

## Scheduling and scraping (workflow 2)

10. **No API, no schedule.** The clock lives inside the API process. With the API stopped,
    nothing is scraped and dead runs are not resumed until it starts again (then the first tick
    runs immediately). The queue also needs `JOBHUNT_SCHEDULER_ENABLED=true`; recovery runs
    either way unless `JOBHUNT_AUTO_RESUME=false`.

11. **Only one scheduler per database.** Two APIs with the queue on and the same `jobhunt.db`
    would plan the same companies twice. The dev copy (`~/Projects/jobhunt-dev`, ports
    8437/5190) has `JOBHUNT_SCHEDULER_ENABLED=false` and its own data folder; keep it that way.

12. **The window cannot cross midnight.** `window_end` must be later than `window_start` on the
    same day. A bad window stops the tick and makes `GET /schedule` return 500.

13. **Three clocks.** Database times are UTC. "Today" for the planner (done today, tried twice
    today) is midnight in `schedule.timezone` (America/New_York). `scrape.log` lines are in the
    machine's local time. A match run's `match_day` is the machine's local date. They agree only
    while the machine is set to New York time.

14. **A manual scrape changes the rules.** `POST /scrape` (the Companies page button) is refused
    while anything runs, pauses both lanes while it runs, and ignores the planner: it scrapes
    every chosen company, including ones that are done today, backing off, or on a cooling host.
    **An empty body means every company** (1,632 on 2026-12-25) except the paused ones. A paused
    company is scraped only when you name it.

15. **Skips that look like bugs.** A company can have an adapter and still not run today: paused,
    done today, two attempts today, six bot checks today, a failure streak (wait 1, 2, 4… days,
    up to 7), `BLOCKED` within the last 7 days, or a host cooling down after it refused us (30
    minutes, or 1 hour after bot checks). `GET /schedule` lists the reasons, and
    [page 2](2-scheduled-scrape.md#how-the-planner-orders-companies) the exact order. One exception: a Workday company whose last run did not finish paging is retried
    the same day even after an `OK`, up to two attempts.

16. **Paused companies are frozen, not closed.** `adapters/paused.yaml` lists companies that are not
    scraped for now, each with the reason: 122 on 2026-12-25, holding 5,318 open jobs. Nobody
    checks whether those jobs are still open, so matching leaves them out, but the Jobs page
    still shows them. *Do:* to bring a company back, delete its line and restart the API.

17. **A bot check is not a rate limit.** Both arrive as HTTP 429. A bot check is never bypassed and
    waiting does not clear it, so it counts neither as a failure of the company nor as one of its
    two daily attempts. After 4 in a row, the run stops contacting that host and puts off the
    companies it had not reached.

18. **A put-off company leaves no trace in the database.** No `company_runs` row, no error, and its
    old status stays. It shows only on the Live scrape page ("Put off") and in `scrape.log`. A run
    can therefore be `done` with fewer companies attempted than planned.

19. **`OK` does not mean the whole list was read.** Look at `company_runs.complete`. A partial run
    adds and updates jobs but closes none. If every run is partial, the open count only grows:
    Jio Platforms shows 4,569 open jobs, and its run on 2026-12-24 saw 526.

20. **Closing missing jobs is guarded, but not completely.** Jobs missing from a fetch are
    closed only if the fetch was complete (the adapter did not flag it partial) and did not
    collapse below half of the active jobs. Two gaps:
    - a drop of less than half still closes: Cognizant went from 1,571 to 1,014 jobs and 600
      were closed. A browser site whose paging stops early looks exactly like a shrinking board;
    - companies with fewer than 10 active jobs have no collapse guard at all.

    Cognizant's paging problem on 2026-12-10 closed real jobs before it was fixed. *Do:* look
    at runs with a large `jobs_closed`, especially for `generic_browser` and `custom_json`
    companies. Closed jobs reopen automatically when seen again.

21. **New ids mean new jobs.** A job is `(company_name, job_id)`. When a company moves to another job
    system, the same postings come back as new and the old ones close: ServiceNow on 2026-12-24
    had 1,044 new and 865 closed. The first-seen dates and history start again, and matching
    shows the jobs as new. *Do:* when you see a large "new" next to a large "closed", check for an
    id change first.

22. **Stored descriptions can be old, and new jobs can have none yet.** When a run skips a
    detail request (known job, posted outside the detail window, host cooling down), the stored
    description and dates are kept, not blanked. A new Workday job seen while the host is cooling
    down is saved without a description until a later run fetches it (Target, 2026-12-21). Workday
    jobs already older than 7 days when first seen wait longer: `workday_catch_up_per_run` in
    `config.yaml` fetches 10 of them per company and run. The Scrape health page lists the
    companies with open jobs that have no text.

23. **Interrupted is resumed; failed is not.** A run whose process died becomes `interrupted`
    and is resumed automatically (at most 5 times, within 48 hours). A run that ended `failed`
    (an unexpected error in the runner) waits for you: `make resume RUN=<id>` or the Resume
    button. Cancelled runs are never resumed.

24. **The company in flight when a process died is scraped twice.** Harmless: jobs upsert on
    `(company_name, job_id)` and a job is "new" only once. Companies without an adapter are not
    checkpointed, so a resume "attempts" them again, at no cost. Put-off companies are tried again too.

25. **Jobs are never deleted.** Closed jobs keep their data (`is_active = false`). The feed
    (`GET /feed/jobs`) moves `updated_at` only on create, content change, close and reopen, not
    when a job is merely seen again.

26. **"Updated" and "edited" are different counts.** `jobs_updated` counts every change to our copy,
    including a missing description that was filled in. `job_events` rows of kind `edited`, and the
    "Updated" badge, mean the employer changed the posting. `job_events` starts on 2026-12-24, so
    older jobs have no `opened` row (use `first_seen_at`).

27. **A reopened job takes its new posting date.** `job_events` keeps the old one. For a source whose
    only date moves with every edit (Accenture), an open job keeps its first date and the move is
    recorded as an edit.

28. **`data/discovery/adapter_coverage.csv` is rewritten after every scrape run**, for every
    company. Git ignores it, because it is only a report: no code reads it, and it can be rebuilt
    from the database and `discovery_results.csv` with `reports.write_coverage_csv()`.

29. **Long jobs have long time limits.** A company's limit is 3× its usual successful duration,
    between 10 minutes and 3 hours; a company that has never succeeded gets the full 3 hours.
    The limit doubles for each timeout in a row, and a config can raise it
    (`minimum_timeout_seconds`). One hung browser company can hold a slow chunk for that long. A
    timeout saves **nothing** of that company, because its jobs are stored only after the whole
    fetch: Genpact lost five runs that way before the doubling was added.

---

## Job matching (workflow 4)

30. **Matching is never scheduled.** Each run is a click. "Today's result" is the latest `ok`
    run of the day; "New today" is computed from `match_first_seen`, so it survives later runs
    the same day.

31. **"New" is permanent per resume.** A job is new the first time any `ok` run puts it in tier
    A or B, and never again for that resume, even if it drops out and comes back. A run with an
    experimental config that matches many jobs marks them all as seen. *Do:* to experiment
    without spending "new", upload the same file again (a new resume row; the file on disk is
    reused) and run on that row.

32. **A failed re-extract blocks matching.** Starting a match needs `resume_profiles.status =
    ok`. If a re-extract fails, the old `parsed` data is still there and still shown, but the
    status is `failed`, so "Find matching jobs" returns 409 "Extract the resume first" until an
    extraction succeeds.

33. **An extraction that dies mid-call stays `extracting`.** It runs inside the API request; if
    the API stops during those 20–50 seconds, nothing marks it failed. Click Extract again.

34. **One match at a time, for any resume.** A second start returns 409 naming the running run.
    A dead match process is marked `failed` (`interrupted`), never restarted: start a new run;
    stored vectors make it fast.

35. **The config is frozen per run.** The run uses the `scoring.yaml` it was started with
    (stored in `match_configs`); editing the file mid-run changes nothing. A bad file is caught
    before the run (400, naming the key), and the Matches card disables the button while
    `GET /scoring-config` reports a problem.

36. **Jobs below the title bar leave no trace.** Only shortlisted jobs get `match_results`
    rows; the run stores just the counts (`active_jobs`, `shortlisted`). A job missing from the
    results was usually cut at the title step.

37. **No experience entries, no requirements embedding.** Then `req_embedding` is empty for
    every job and the requirements score is the keyword score alone (or 0). Internships count as
    experience entries here but not for years of experience.

38. **No description is "unknown", not "no match".** A job stored without text gets a fixed
    requirements score (`no_description_score: 0.35` in `scoring.yaml`), exactly tier B's bar: with
    a good title it can reach B, never A. The results page and the CSV (`description_missing`) mark
    it. Runs from before 2026-12-25 scored these jobs 0, so do not compare their tiers directly.

39. **The first run is slow; later runs are fast.** About 3.5 minutes the first time (the model,
    about 64 MB, downloads once; every title is embedded), seconds afterwards. A resume with broad
    titles shortlists more jobs and embeds more requirement texts on its first run (resume #8:
    18 minutes, then 18 seconds). `data/embeddings.db` can be deleted at any time; the next run
    rebuilds what it needs.

40. **Where a resume goes.** Matching sends nothing out. Extraction sends the file to the
    provider in `JOBHUNT_RESUME_MODEL` (Gemini today, needs `GEMINI_API_KEY` in `.env`).

---

## Everywhere

41. **No authentication.** The API trusts whoever can reach it; it is meant for localhost.
    Put it behind a key or a private network before exposing it.

42. **SQLite has one writer.** Two scrape lanes and a match process can write at once; the
    second writer waits up to 60 seconds (`busy_timeout`) instead of failing. Long waits show up
    as slow checkpoints, not errors.

43. **Production and dev share code, not data.** This folder is production (ports 8427/5180,
    the real `data/`); experiments belong in `~/Projects/jobhunt-dev` (8437/5190), which has its
    own `data/` and its scheduler off.
