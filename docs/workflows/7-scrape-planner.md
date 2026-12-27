# Workflow 7: how the planner picks what to scrape next

**In short:** once a minute the scheduler asks the planner "what is due now?". The planner looks at
every company's recent runs, drops the ones that should not run yet, sorts the rest, and hands back
a short batch (a "chunk") for each idle lane. When nothing is due, nothing runs. A quiet
afternoon is therefore usually a finished queue, not a stuck one.

[Page 2](2-scheduled-scrape.md) covers the whole scheduled scrape. This page covers only the
decision in the middle of it, then uses one real day to explain gaps between runs.

---

## View A: one decision, in plain language

```mermaid
flowchart TD
    T(["Every minute"]) --> W{"Between 09:00 and 18:00<br/>New York time?"}
    W -->|no| Z(["Do nothing"])
    W -->|yes| L{"Is this lane free?<br/>(checked for fast, then slow)"}
    L -->|"no: its last chunk or a<br/>manual scrape is running"| Z
    L -->|yes| S["<b>1. Skip</b> companies that<br/>should not run yet"]
    S --> G["<b>2. Sort</b> the rest:<br/>overdue, quick, slow, failed last time"]
    G --> C["<b>3. Cut</b> a chunk from the top:<br/>about 10 minutes of work, at most 25 companies"]
    C -->|"nobody due in this lane"| Z
    C -->|"at least one"| R["Start a scrape process"]
    R -.->|"ends; next minute, decide again<br/>from the new results"| T
```

### Step 1: who is skipped

Checked in this order; the first match wins.

| # | Skipped because | Until |
|---|---|---|
| 1 | Paused in `adapters/paused.yaml` | You delete its line and restart the API |
| 2 | `BLOCKED` (403, robots.txt, bot wall) | 7 days after its last try |
| 3 | Done today: it has an `OK` run since midnight | Midnight, New York time |
| 4 | 6 bot checks today | Midnight |
| 5 | 2 other attempts today | Midnight |
| 6 | Backing off: 2 or more failures in a row | 1, 2, 4, then 7 days after the **last failure**, to the minute |
| 7 | Its host is cooling down after refusing us | At least 30 minutes after a 429/503, 1 hour after 4 bot checks in a row |

Exceptions: a Workday board whose paging did not finish ignores rule 3, so it can run twice in a
day. 429s and bot checks do not count as failures in rule 6. After a connection error, the wait in
rule 6 is at most 1 day. Companies without an adapter are never considered.

### Step 2: the order

| Group | Who |
|---|---|
| −1 | No success for over 48 hours, or never |
| 0 | Last run OK, usually under 2 minutes |
| 1 | Last run OK, usually 2 minutes or more |
| 2 | Last run failed, or a Workday board whose paging did not finish |

No success for over 24 hours moves a company up one group. Inside a group, companies with fewer
bot checks today go first, then those that have waited longest since a success.

### Step 3: lanes and chunks

| | Fast lane | Slow lane |
|---|---|---|
| Who | Everything else | Usually 2 minutes or more; Workday, SmartRecruiters, TurboHire and browser sites; an Oracle company until its first success |
| Companies at once | 8 | 4 |
| Work per chunk (10 min × companies at once) | 80 min | 40 min |

- **The estimate** is the median of the last 5 successful runs. A company that never succeeded
  counts as the median of its recent failures, **at most 10 minutes**; one that never ran, 1 minute.
- A chunk always takes at least one company, even if that one is over the budget.
- A lane starts its next chunk only when **every** company in the current one has finished, so one
  long company holds its lane.

---

## View B: which code does it

```mermaid
flowchart LR
    TICK["api/scheduler.py<br/>_tick(), every 60 s"] --> BUSY["api/launcher.py<br/>lane_busy()"]
    TICK --> NC["api/scheduler.py<br/>next_chunk()"]
    NC --> PLAN["planner.py plan()<br/>skip, estimate, sort"]
    NC --> CUT["planner.py next_chunk()<br/>cut to the budget"]
    PLAN --> P1["adapters/runner.py<br/>paused()"]
    PLAN --> P2["adapters/registry.py<br/>adapter_for()"]
    PLAN --> P3["crawl/cooldowns.py<br/>active()"]
    TICK --> START["api/launcher.py start()"]
    START ==> PROC[["python -m jobhunt.scrape"]]
    API["GET /schedule<br/>api/scheduler.py status()"] --> PLAN
```

To change behaviour: the window and chunk size are in `config.yaml` under `schedule`. The lane sizes
are `LANE_CONCURRENCY` in [scheduler.py](../../backend/jobhunt/api/scheduler.py). The other limits
are constants at the top of [planner.py](../../backend/jobhunt/planner.py), except the host cooldown
(`crawl.host_cooldown_minutes` in `config.yaml`).

---

## View C: what it reads and writes

```mermaid
flowchart LR
    CR[("company_runs<br/>status, duration, error, time")] --> P["planner"]
    CO[("companies<br/>status, last success, last note")] --> P
    HC[/"data/scrape/host_cooldowns.json"/] --> P
    PZ[/"adapters/paused.yaml, overrides.yaml<br/>(read once, at API start-up)"/] --> P
    CFG[/"config.yaml schedule"/] --> P
    P -->|"company names, in order"| X[["scrape process"]]
    X -->|"one row per company"| CR
    X --> CO
    X --> HC
```

The planner writes nothing. Its only memory is what earlier scrapes saved.

---

## One company, step by step: Hasura

| When (New York) | What happened | What the planner does next |
|---|---|---|
| Dec 24, 09:04 | `OK` | Done today |
| Dec 25, 16:40 | HTTP 503, first failure in a row | Host cools down for 30 minutes |
| Dec 25, 17:11 | HTTP 503 again, second in a row | Back off 1 day: not before Dec 26, 17:11 |
| Dec 26, 09:00 to 17:11 | Nothing | Skipped at every tick |
| Dec 26, 17:20 | Runs alone and fails, third in a row | Back off 2 days: not before Dec 28, 17:21 |

It ran at 17:20 and not 17:11 because the laptop was asleep at 17:11. The wait is counted from the
last failure, so **a company that failed in the afternoon is retried in the afternoon**. That is why
late runs are often one to four companies, all failing.

---

## A real day: 2026-12-26

| Time | What ran | Why |
|---|---|---|
| 09:53 to 11:46 | 62 chunks, nearly back to back | Full queue |
| 11:46 to 12:22 | Nothing | Workday answered with bot checks and was cooling down until 12:21:52. Its 44 companies were all that was left |
| 12:22 to 13:15 | 8 slow chunks | Workday again |
| 13:15 to 16:59 | 7 tiny fast chunks, about 3 minutes in total, all failures | Queue empty: 767 companies done today. Only expired backoffs came due |
| 16:59 to 06:28 next day | One slow chunk: Kotak Mahindra Bank and Marriott | Their backoff ended at 16:58. Real work was 81 and 172 minutes, but the laptop kept going to sleep |
| 17:20 | Hasura | See above |

The planner's estimate for that last chunk was "~20 min". Neither company had ever succeeded (both
hit the 3-hour limit twice on Dec 25), so each counted as 10 minutes.

**Dec 25 had gaps for a different reason.** The same two companies sat in the *fast* lane and held
it from 10:59 to 14:00, then held the slow lane from 13:58 to 16:58. Since then, an Oracle company's
first scrape always goes to the slow lane.

---

## "Why is nothing running?"

Open the schedule box on the Companies page, or run:

```bash
curl -s localhost:8427/schedule
```

| You see | Meaning |
|---|---|
| `due_now` is 0, `done today` is high | Finished for the day. Normal |
| `due_now` is 0, `host cooling down` is high | Waiting for a shared host, usually Workday. Resumes by itself |
| `due_now` is above 0 but one lane is idle | The due companies belong to the other lane; see `lanes` |
| `due_now` is above 0 and a run is active for hours | A long company holds that lane. See the Live scrape page |
| `enabled` is false, or no answer | The queue is off or the API is not running |

For past days, compare the gap with when the laptop slept:

```bash
pmset -g log | grep -E " (Sleep|Wake|DarkWake) +" | tail -40
```

## Things that surprise people

- **Each company gets one success a day.** Free time in the afternoon is not used for a second look,
  so a job posted at 11:00 at a company scraped at 09:10 is found the next day.
- **Sleep stretches a run; it does not end it.** The process freezes and continues on wake. Its time
  limit does not count time asleep.
- **After a sleep, two times disagree.** `company_runs.finished_at` is start time plus working time,
  so sleep is missing from it: Marriott shows Dec 26, 19:52, but was saved on Dec 27 at 06:28.
  `scrape_runs.finished_at` and `scrape.log` have the real time. "Done today" reads the first one,
  so both companies are due again on Dec 27.
- **The window end is soft.** At 18:00 nothing new starts, but a running chunk finishes.

Times on this page come from the database, `scrape.log` and the macOS power log, checked on
2026-12-27. For each function, see [planner.md](../code/backend/jobhunt/planner.md) and
[scheduler.md](../code/backend/jobhunt/api/scheduler.md).
