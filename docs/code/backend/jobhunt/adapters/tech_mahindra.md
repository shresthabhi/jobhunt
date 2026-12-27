# `backend/jobhunt/adapters/tech_mahindra.py`

**Source:** [tech_mahindra.py](../../../../../backend/jobhunt/adapters/tech_mahindra.py)
**In one sentence:** Reads Tech Mahindra's own careers site, where a job page opens only after pressing the job's button in the list.

## How it works

1. GET the IT list, `CurrentOpportunity.aspx`: 12 jobs a page.
2. For each job without a stored description, send the list's form with that job's button, then GET
   `JobDetails.aspx`. The site remembers the job by cookie, so the two requests run back to back.
3. Next page: send the form with the pager's target. Stop when no next page is offered.
4. The same for the BPS list, `BPSOpportunity.aspx` (empty on 2026-12-27).

Nothing personal is sent, and pressing the button does not apply: that is a later step behind a sign-in.

## Rules

- **Chosen when** the careers address is on `careers.techmahindra.com`.
- **Right job:** the page's title must equal the card's, otherwise the job keeps no text.
- **No cache:** every job has the same address, so answers are not read from or written to disk.
- **Slow down (429/503) or a bot check:** no more job pages this run; the list is still read in full.
- **Complete or not:** a list page that fails, or a pager that repeats jobs, marks the run partial, so nothing is closed.

## Fields

| Field | From |
|---|---|
| `job_id` | the card's hidden `HdnJobCode` |
| title, department | the card |
| description | "Job Summary" on the job page, then the skill set and job reference |
| `posted_date`, `closing_date` | "Job Post Date" and "Job Expiry Date", day first |
| location, country | the job page ("PUNE [India]"), else the card |
| experience | the job page, else the card |
| links | the list page |

## Limits

- There is no address per job. Published links carry a signature only the site can make, so ours open the list; the job reference is in the description.
- Some jobs abroad answer "This job does not belong to your country". They stay without text and are asked for again on later runs.
