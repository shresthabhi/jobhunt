# To revisit: jobs saved without a description

Companies whose jobs come without any description, why, and what to try. A job without a
description can't be compared with a resume beyond its title and years of experience.

**102 companies are paused** (113 on 2026-12-25) ([`paused.yaml`](../../backend/jobhunt/adapters/paused.yaml)):

| Group | Companies | Where below |
|---|---|---|
| Set up in the coverage search of 2026-12-25 | 40 | sections 1, 2, 4, 5 and 6 |
| Darwinbox, which refuses job pages | 24 | section 2 |
| Already in production, no stored job has ever had text | 38 | section 8 |

Workday companies (section 3) and companies where only some jobs have text (sections 7 and 9) are
**not** paused. Numbers are jobs in all countries on 2026-12-25.

What paused means: the scheduler and whole-list scrapes skip the company, and matching leaves out
its stored jobs. Those jobs stay in the job list, but nobody checks any more whether they are open.

To bring one back:

1. Fix its settings, then run `make scrape ARGS="--company 'Name' --exact"` (naming a company works
   while it is paused).
2. Check that its jobs have text.
3. Delete its line in `paused.yaml` and restart the API.

How jobs without text are handled for everyone else is in the last section.

# Continue here (status on 2026-12-27)

The work goes one company at a time: find out why the text is missing, fix it in `jobhunt-dev`, test it
on every live job, then merge, scrape that company, check the stored jobs and unpause it.

**Fixed so far:** Knorr-Bremse, Jubilant Pharmova, Sansera, Mastek, Schindler, Moglix, Decathlon,
Compass Group, Royal Orchid Hotels, ACT Fibernet, CMS, Goldman Sachs, Swiggy, Barclays, Rippling, Fynd,
Thoughtworks, Tech Mahindra, Zee, ICICI Prudential Life, Can Fin Homes,
ManpowerGroup, Canara HSBC Life, TCS.

**Not finished: Hitachi Energy India** (2,339 jobs). The fix is live, but its site is slow and a scrape
stops at 3 hours without saving anything. Job pages it has read are kept for 72 hours, so run it again
until it finishes: `make scrape ARGS="--company 'Hitachi Energy India' --exact"`.

| Where they stand | Companies | Jobs without text |
|---|---|---|
| Cause unknown, still to investigate | 63 | about 1,010 |
| Cause known, fix not built | 20 | about 15,000 |
| Site refuses or hides the text | 35 | about 5,200 |
| Looks blank on the employer's side | 6 | about 5,000 |

Not in the table: Hitachi; Jio and 42 Workday companies (left to time, section 3); 59 companies missing
about 4 texts each. Numbers for companies added on 2026-12-25 are from that day.

**Next, in this order**

1. Aditya Birla Capital (4,157), the largest left (section 1). Sample 15 or more job pages of all
   ages first: Canara looked readable from one page, but two jobs in three were blank.
2. The Workline reader (below).
3. The very small companies can wait until after launch.

First check whether the list itself can send the text (Goldman Sachs did): that needs no job pages.

**The 63 with an unknown cause:** 35 in section 8 (all except Blue Star, ValueLabs and CARE Ratings), the 18 in
section 6, and 10 that are not paused: Dalmia Bharat (68),
Somany Ceramics (49), ThoughtSpot (38), eClerx (31), PhonePe (25), Azim Premji University (24), Home First
Finance (20), Dr Lal PathLabs (10), Patanjali Foods (9), Spandana Sphoorty (7).

**The 20 with a known cause:** the 10 in section 1; the 4 in section 5 (PDFs or notices);
and 6 on Workline: PNB MetLife (8,824, mostly blank), Blue Star (562, has text), Dr. Agarwals Eye Hospital
(523, mostly blank), SBI Funds Management (35, text), Pidilite (20, text), CARE Ratings (2).

**The 35 that refuse or hide it:** section 2 (24 Darwinbox companies and 8 others), ValueLabs (encrypted
feed, which we don't decrypt), Teleperformance (552; Workday HTTP 429) and Info Edge (62; HTTP 403).

**The 6 that look blank:** Aster DM (1,796), Fortis (1,338), Startek (1,213), Havells (429), Berger Paints
(136), all on Oracle, and UltraTech (84; its feed has no description field).

## Ideas agreed but not built

* **Workline reader**, one for all Workline companies. Take the text from the list, else from the
  `JobSpecificationFile` PDF. Never use `MRFDetailFile`. Experience is in months: divide by 12.
* **`jobs.description_checked_at`**, to come last, once links and readers are fixed. Use the list's text if it
  has one. Otherwise open the job page (and its PDF) once, save any text and set the date either way. Never
  open that job again unless another route is found. Set the date only when the page really loaded, allow
  clearing the dates of one company, and list the companies whose pages were opened without finding text.
  Until then, blank jobs are asked for again on later scrapes (up to 557 at the Rekrutek companies).

## 1. The text is readable, we just don't open the job page yet

| Company | Jobs | What was seen | What to do |
|---|---|---|---|
| Aditya Birla Capital | 4,157 | Job pages exist but are about 4 MB each | Fetch for new jobs only, or find a lighter source |
| CGI | 196 | One job page opened on a plain request, with schema.org JobPosting (the search agent had noted that a session is needed) | Try a `detail` step or `type: browser` |
| KUKA | 194 | Same, on swisslog.com. Only 1 India job, so low value | Same |
| Bank of America | 124 | Same | Same |
| FedEx | 95 | Same | Same |
| Khaitan & Co | 92 | Job page has some text; the full description is a PDF | Check whether the page text is enough |
| AB InBev India | 30 | Text is on the SenseHQ job page | Add a `detail` step |
| TTEC | 24 | Text is inside a script on the Taleo page | Small Taleo adapter |
| Shakti Pumps | 109 | Text is behind `jd.php`; 81 of the 109 also have no location | Add a `detail` step |
| Jumbotail | 9 | Job page is readable; the config has a `detail` step that returns nothing | Fix the selector |

One page per company was opened to check this, so confirm on more before relying on it.

## 2. The job page refuses us

We don't get past bot checks, logins or access tokens, so these stay empty unless the employer
publishes the text somewhere else.

| Why | Companies (jobs) |
|---|---|
| Darwinbox allows some job lists but refuses job pages (HTTP 403) | RateGain (20), MobiKwik (18), Thermax (15), KreditBee (12), Praj Industries (10), Redington (7), Delhivery (7), Piramal Finance (5), Moneyview (5), Orient Electric (5), Sai Life Sciences (3), BharatPe (1), HealthifyMe (1), V-Guard Industries (1), EPL Limited (1) |
| List is on the employer's own site, job pages are on Darwinbox | Sonata Software (113), Emeritus (56) |
| List is on the employer's own site, job pages are on PeopleStrong | Larsen & Toubro (3,612), Lodha (45) |
| Job pages are on Workday, which answered HTTP 429 | PwC India (498) |
| Job pages answer with a bot check (HTTP 202) | Alfa Laval India (22), Willis Towers Watson (WTW) (14) |
| Job pages fail on the employer's side (HTTP 500) | Aragen Life Sciences (9) |

Nine more Darwinbox companies are paused for the same reason but listed no jobs when last tried:
IIFL Finance, ManipalCigna Health Insurance, Polycab India, Shree Cement, Sonalika Tractors, Sterling and Wilson Renewable Energy, UNO Minda, Yashoda Hospitals, Zydus Lifesciences.

## 3. Workday: partly our own setting

Aptiv India (205), Vanguard (90), Northern Trust (78), IQVIA (34), Dow (34), Pfizer India (25),
Cohesity (14), The Coca-Cola Company (5).

Two causes. Our own limit skips the text of jobs older than 7 days, to keep the number of requests
down. And Workday stops answering job pages after a number of requests (HTTP 429); in these tests even
new jobs got no text.

**Decided 2026-12-26: keep 7 days for normal runs.** Most missing texts date from when scraping began or
from a gap, and they shrink by themselves: new jobs are covered, old ones close, and each run also asks
for the 10 newest of the older jobs per company (`scrape.workday_catch_up_per_run`). What time alone does
not fix is a gap: after more than 7 days without a successful run, the next run now goes back 30 days
(`scrape.workday_detail_days: null`). Pages are opened newest first. Details:
[workday.md](../code/backend/jobhunt/adapters/workday.md#how-old-a-job-may-be-and-still-get-its-description).

Open Genpact, Jio and other Workday jobs without text on 2026-12-26: 4,219, of which 939 were posted in
the last 30 days. Look again before going live, about 2027-01-26.

## 4. The page format isn't handled

None left. Schindler India (11 jobs), Mastek (21), Knorr-Bremse India, Jubilant Pharmova and Sansera
Engineering use SuccessFactors pages that our reader missed until 2026-12-26: the text is labelled
"Job Description", or the page has no title field. About 40 Jubilant jobs still hold the employer's
unfilled template ("add text here"). Schindler was switched back on 2026-12-26.

## 5. Notices or PDFs instead of a description

RITES (18), IDBI Bank (12), Tata Trusts (11), Cochin Shipyard (1). The text is in a PDF or a general
recruitment notice. Needs PDF reading, which we don't do for descriptions today.

## 6. The list has no text, and the reason isn't worked out yet

Suryoday Small Finance Bank (43), Paras Health (35), Capri Global Capital
(20), Tally Solutions (20), M2P Fintech (18), CreditAccess Grameen (14), SRF (13), Easy Trip Planners
(EaseMyTrip) (12), C5i (formerly Course5 Intelligence) (11), Bagmane (9), PN Gadgil Jewellers (7), Chai
Point (7), Crompton Greaves Consumer Electricals (5), Molbio Diagnostics (3), Hindustan Coca-Cola
Beverages (3), Sir Ganga Ram Hospital (2), Snowman Logistics (1), Lemon Tree Hotels (1).

Start with Suryoday, which has the most jobs.

## 7. Only some jobs have text

| Company | With text | Note |
|---|---|---|
| Teleperformance India | 485 of 1,036 | The feed leaves it out for the rest |
| GlobalLogic | 328 of 379 | Not checked |
| Info Edge | 224 of 286 | Not checked |
| Zypp Electric | 16 of 18 | Not checked |
| Adda247 | 14 of 17 | Not checked |
| Vedantu | 2 of 3 | Not checked |

Mastek was the seventh; fixed (section 4).

**Siemens** had text for 248 of 961 in one test; that was not confirmed in a second one.

## 8. Already in production: no stored job has ever had text

About 1,220 open jobs. The reasons have not been looked into one by one yet. Start from the top: the first
five hold most of the jobs.

Blue Star (562), ValueLabs (148), ideaForge Technology (58), Mercedes-Benz Research and Development India (49), Garuda Aerospace (44), Lava International (39), Searce (38), BDO India (32), Gnani.ai (27), Sify Technologies (26), Dezerv (19), Arvind Limited (17), Addverb (15), Chalo (15), Data Patterns (12), HyperVerge (12), River (12), PierSight (10), BillDesk (9), Blowhorn (8), CavinKare (8), Mercer Mettl (8), Barbeque Nation (7), Wysa (6), Xpressbees (6), Envision Energy India (5), Muthoot Microfin (5), Agnikul Cosmos (4), Appknox (3), TakeMe2Space (3), AXISCADES (2), Bitwise (2), CARE Ratings (2), ESDS Software Solution (2), CynLr (1), Exide Industries (1), Genesys International (1), Pratilipi (1).

## 9. Already in production: many jobs without text, not paused

Jio (1,842 of 4,569 open jobs), Aster DM (1,796 of 2,430) and Genpact (1,050 of 1,822) are the
largest. For the current list, see "Open jobs without a description" on the Scrape health page.

**Moglix** was fixed on 2026-12-26: it has 141 jobs, all with text. The 2,300 counted before were the
same jobs stored again on every scrape under new ids; those rows are closed.

**Decathlon India** was fixed on 2026-12-26: it has 351 jobs, all with text, read from its per-job call.

**Rekrutek companies** were fixed on 2026-12-26; the text is only in the per-job call. Compass Group India
has text for 244 of 244 jobs, Royal Orchid Hotels 280 of 378, ACT Fibernet 115 of 298 and CMS Info
Systems 49 of 325. The rest are really blank: their pages show only an application form.

**Goldman Sachs** was fixed on 2026-12-26: 154 of 155 jobs have text. Its list sends the text when our
request asks for that field, so no job page is opened. Worth trying first at other GraphQL lists.

**TCS** was fixed on 2026-12-27: a browser opens each job from the list. All 1,258 jobs have text; 90 of them only
skills and qualifications, which is all their page shows. It gives a closing date but no posting date.

**Canara HSBC Life** was fixed on 2026-12-27: 994 of 3,137 jobs have text, the rest are blank on its site. The list
shows the start of the text, so only the 829 cut-off ones need their page. All ages are kept (decided
2026-12-27); posts older than a week have no exact date, so they are sorted by the day we first saw them.

**ManpowerGroup India** was fixed on 2026-12-27: a browser opens each job page from the list. All 66 jobs have
text; three only say "JD attached". Its data feed is encrypted, which we don't decrypt.

**Zee, ICICI Prudential Life and Can Fin Homes** were fixed on 2026-12-27. Zee: 117 of 163 have text, the
other 46 are blank on its own pages. ICICI: all 145, but its site shows at most 150 openings, so closed jobs
can't be detected. Can Fin: all 63, a line or two each, which is all it publishes.

**Tech Mahindra** was fixed on 2026-12-27: its job pages open only through the list's button, so it has its
own reader. 494 of 501 jobs have text; the other 7 are in Japan and answer "This job does not belong to your
country".

**Barclays (72 jobs), Rippling (90), Fynd (67) and Thoughtworks (45)** were fixed on 2026-12-27: their lists
have no text, each job's page or record does. All 274 jobs have it.

**Swiggy** was fixed on 2026-12-26: its list has no text, the SmartRecruiters page of each job does. 117 of
122 jobs have a real description; the other 5 hold only a standard footer or "NA". SmartRecruiters'
robots.txt asks crawlers to stay out, so this needs `crawl.respect_robots_txt: false`.

# What happens to jobs without a description (companies that are not paused)

* **Asking again.** Only a job with stored text counts as known. The others are asked for again on
  every run where the adapter opens job pages. Workday does this for 10 older jobs per company and
  run. Companies read from a job list alone never ask again: the list is all there is.
* **Matching.** Missing text counts as unknown (`requirements.no_description_score`, 0.35), not as a
  mismatch (0). Such a job can reach tier B on title and experience, never tier A, and the match
  page marks it "No description, check the posting".
* **Seeing it.** The Scrape health page lists the companies with the most open jobs without text.

# Related: jobs with no country

These boards don't say where the job is, so the country is empty. The jobs are saved, but views and
searches that filter on India won't show them: Access Healthcare (28), Truechip Solutions (20),
Jumbotail (9), HBL Engineering (6), Incedo (6), IDS Next (5), DeepTek (3), and Jindal Steel (2, which says
only "Delhi NTH").

To fix: set `default_country: India` with a `default_country_reason` in the config, but only where the
employer clearly hires only in India or the list is its India page. Truechip also has a job titled
"Full-Time", so its title selector needs a fix.
