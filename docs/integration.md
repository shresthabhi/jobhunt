# Integration: consuming jobs from another service

This backend only scrapes. The planned **onboarding + resume-matching service** keeps users,
resumes, matches, suggestions, application tracking and saved searches in its *own* database, and
keeps a local copy of jobs in sync through one endpoint: **`GET /feed/jobs`**.

Source: [`backend/jobhunt/api/feed.py`](../backend/jobhunt/api/feed.py)
([explained](code/backend/jobhunt/api/feed.md)).

```mermaid
sequenceDiagram
    participant M as Matching service
    participant F as jobhunt /feed/jobs
    M->>F: GET /feed/jobs?limit=500              (first sync)
    F-->>M: items[500], next_cursor=c1, has_more=true
    M->>F: GET /feed/jobs?cursor=c1
    F-->>M: items[...], next_cursor=c2, has_more=false   (caught up)
    Note over M: store c2; upsert items by id; drop is_active=false from matching
    M->>F: (every few minutes) GET /feed/jobs?cursor=c2
    F-->>M: only jobs created / edited / closed / reopened since c2
```

---

## The contract

`GET /feed/jobs`

| Parameter | Default | Meaning |
|---|---|---|
| `cursor` | — | The `next_cursor` from the previous response. Opaque; store it as-is |
| `since` | — | ISO datetime for a first sync that should start later than the beginning (ignored when `cursor` is given) |
| `limit` | 500 | 1–2000 items per page |
| `include_description` | `true` | `false` drops `description_text`/`description_html` (smaller pages) |
| `active_only` | `false` | Skip closed jobs. Only for a one-off snapshot: an incremental sync **needs** closures |

Response:

```json
{
  "items": [
    {
      "id": 18734,
      "company_id": 42,
      "company_name": "Razorpay",
      "job_id": "4567890",
      "role_title": "Senior Backend Engineer",
      "department": "Engineering",
      "posted_date": "2026-11-28",
      "location_raw": "Bengaluru, Karnataka, India",
      "city": "Bengaluru", "state": "Karnataka", "country": "India",
      "workplace_type": "hybrid",
      "employment_type": "Full-time",
      "experience_raw": "5+ years", "experience_min_years": 5, "experience_max_years": null,
      "salary_raw": null, "salary_min": null, "salary_max": null,
      "description_text": "…", "description_html": "<p>…</p>",
      "apply_url": "https://…", "source_url": "https://…", "source_platform": "Greenhouse",
      "first_seen_at": "2026-11-28T07:12:03", "last_seen_at": "2026-12-01T09:40:11",
      "updated_at": "2026-11-28T07:12:05",
      "is_active": true
    }
  ],
  "next_cursor": "MjAyNi0xMS0yOFQwNzoxMjowNXwxODczNA==",
  "has_more": true
}
```

(Every field of `GET /jobs/{id}` is present; values here are illustrative. Unknown values are
`null` — never guessed.)

### Guarantees

* **Order:** items come in `(updated_at, id)` order. A page never repeats or skips an item
  relative to the previous cursor.
* **What triggers an item:** a job appears when it is **created, its content changes, it closes,
  or it reopens**. Being seen again by a scrape does *not* make it reappear, so a quiet day yields
  a small feed even though ~38 k jobs were re-checked.
* **Full state, not diffs:** each item is the job's complete current state. Upsert by `id`.
* **Closures:** `is_active: false` means the job disappeared from the company's board. Remove it
  from matching; keep it if you show application history.
* **Settling:** rows changed in the last 60 s are held back (`SETTLE_S`), so a slow concurrent
  commit can never be skipped. The feed is therefore ~1 minute behind the database.
* **At-least-once:** after a crash on *your* side, re-reading from an older cursor is safe;
  upserts make duplicates harmless.
* **Times** are UTC without a timezone suffix.

### Sync loop (reference)

```python
cursor = load_cursor()            # None on the very first run
while True:
    page = get("/feed/jobs", params={"cursor": cursor} if cursor else {}).json()
    with db.transaction():
        for job in page["items"]:
            upsert_job(job)                    # by job["id"]
            if job["is_active"]:
                enqueue_rematch(job["id"])     # re-embed / re-score only what changed
            else:
                retire_job(job["id"])
        save_cursor(page["next_cursor"])       # same transaction as the upserts
    cursor = page["next_cursor"]
    if not page["has_more"]:
        sleep(300)                             # caught up: poll again in a few minutes
```

Save the cursor in the same transaction as the upserts; then a crash can only replay, never lose.

---

## Other useful endpoints

| Endpoint | Use |
|---|---|
| `GET /jobs/{id}` | One job, plus the list of stored files |
| `GET /jobs/{id}/history` | When the job opened, was edited, closed and reopened, oldest first (recorded from 2026-12-24) |
| `GET /jobs/{id}/files/{name}` | A stored file (e.g. an attached JD PDF). HTML is served as inert text |
| `GET /jobs?q=…&country=…` | Ad-hoc search (FTS) — handy for debugging, not for syncing |
| `GET /companies`, `GET /companies/{id}` | Company metadata (sector, careers URL, scrape status) |
| `GET /health` | Liveness + counts |

The OpenAPI schema is at `/openapi.json` (interactive docs at `/docs`) — generate a typed client
from it rather than hand-writing models.

---

## What belongs in the matching service

| Concern | Lives in | Notes |
|---|---|---|
| Users, auth, onboarding | matching service | |
| Resumes (files + parsed profile) | matching service | |
| Job embeddings / features | matching service | Recompute only for feed items (they changed) |
| Matches, scores, suggestions | matching service | Key on jobhunt `jobs.id` |
| Application tracking, saved searches, notes | matching service | Removed from jobhunt on 2026-12-01 |
| Job postings, companies, scrape health | **jobhunt** | Read-only for others |

Treat jobhunt `jobs.id` as the foreign key. It is stable for the life of a posting
(`(company_name, job_id)` is unique and rows are never deleted).

---

## Security

The API has no authentication today and listens on localhost (port 8427). Before the matching
service calls it across a network, either keep both on a private network / same host, or add an
API-key check (a FastAPI dependency on the feed router) and terminate TLS in front of it.
