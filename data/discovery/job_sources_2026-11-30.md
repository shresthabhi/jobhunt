# Other job and company sources (researched 2026-11-30)

"Checked" means the live API response, feed, robots.txt or docs page was read on 2026-11-30.
"Unverified" means it was not confirmed. No terms-of-service page was read in full: Instahyre and
Foundit returned 403, and Wellfound's general terms were not found.

## 1. Job boards and aggregators with APIs, feeds or allowed access

| Name | URL | Type | Access and restrictions | Usefulness |
|---|---|---|---|---|
| Himalayas | himalayas.app/jobs/api (docs /docs/remote-jobs-api) | API | **Checked.** Free and works without a key; a free key gives 60 requests/min and 10k/day. `/jobs/api/search?country=India` works. `locationRestrictions` on each job; a status endpoint returns 410 for closed jobs. Terms: credit Himalayas with a link, apply through their `applicationLink`, don't pass jobs on to other boards. | Med-high (remote roles open to India) |
| Remotive | remotive.com/api/remote-jobs | API | **Checked.** Jobs are delayed 24h. At most ~4 fetches/day, link-back credit, no resubmitting jobs to third parties. | Med |
| RemoteOK | remoteok.com/api | API | **Checked.** The first array element is the legal notice (link back with a follow link, credit Remote OK). Mostly US/global roles. | Low-med |
| We Work Remotely | weworkremotely.com/remote-jobs.rss | RSS | **Checked.** Mostly "USA Only" roles. | Low |
| Jobicy | jobicy.com/api/jobs | API | **Checked.** India isn't in the listed geo options; attribution required; sync hourly at most. | Low |
| Arbeitnow | arbeitnow.com/api/job-board-api | API | **Checked.** Europe only; commercial use needs a paid agreement. | Low |
| Hasjob | hasjob.co/feed | Atom | **Checked.** Has a `location` field; current posts are mostly non-tech or low quality. | Low |
| YC Work at a Startup | workatastartup.com | board | Job details need a YC login; use the YC company data in section 3 instead. | Med (indirect) |
| Wellfound | wellfound.com | board | No public API; strong anti-bot protection, which the tool's rules say not to bypass. **Use by hand only.** | High content, not integrable |
| Instahyre | instahyre.com | board | **Checked:** robots.txt blocks nothing; `/sitemap.xml`. No API. Terms page returned 403 (unread). Read the terms before any crawling. | High content, med feasibility |
| Cutshort | cutshort.io | board | **Checked:** robots.txt blocks job pages (`/view/j/`, `/vj/`) and company pages (`/view/c/`); `sitemap_companies.xml` exists. Company names only. | Low-med (discovery) |
| Hirist | hirist.tech / hirist.com | board | **Checked:** robots.txt blocks only system folders; `Crawl-delay: 10`; sitemap `new_sitemap_index.xml`. Terms (hirist.tech/terms) not read. Tech-focused. | Med-high if terms allow |
| iimjobs | iimjobs.com | board | **Checked:** robots.txt like Hirist's. Mostly non-tech roles. | Low |
| Foundit (Monster India) | foundit.in | board | robots.txt returns 403 (blocked). Skip. | Skip |
| Arc.dev | arc.dev | board | No public API found (unverified). | Low |

## 2. Finding more companies on public ATS boards

| Name | URL | Access | Usefulness |
|---|---|---|---|
| LastRound ATS Company Directory | datahub.io/lastroundai-hiring-data/lastroundai-hiring-data/ats-directory | **Checked.** CSV under CC BY 4.0, Aug 2026 snapshot: 9,935 companies mapped to board slugs (Greenhouse 4,966, Ashby 2,856, Lever 2,113). Probe each slug's public API and keep boards with Bengaluru/Pune/Gurugram/Noida jobs. | **High** |
| Greenhouse / Lever / Ashby public APIs | boards-api.greenhouse.io/v1/boards/{slug}/jobs, api.lever.co/v0/postings/{slug}?mode=json, api.ashbyhq.com/posting-api/job-board/{slug} | Public, no key; the tool already has adapters for all three. | High |
| Common Crawl URL index | index.commoncrawl.org | Free CDX index: query `jobs.lever.co/*`, `boards.greenhouse.io/*`, `jobs.ashbyhq.com/*`, `*.myworkdayjobs.com`, `*.darwinbox.in` to collect slugs (query format unverified). | **High** |
| Brave Search API | brave.com/search/api | `site:jobs.lever.co Bengaluru`-style queries (paid tiers). Google Custom Search JSON API is closed to new customers and shuts down 1 Jan 2027 (checked); Bing's API was retired. | Med |

## 3. Company discovery and community sources

| Name | URL | Access | Usefulness |
|---|---|---|---|
| YC companies (yc-oss) | yc-oss.github.io/api/companies/hiring.json | **Checked.** Unofficial, updated daily: `isHiring`, `regions`, `all_locations`, `stage`, `team_size`. Filter regions to India, then detect each company's ATS. | **High** |
| Hacker News "Who is hiring" | hn.algolia.com/api/v1 | Official Algolia API (exact syntax and limits unverified). Monthly thread; filter for India/Bangalore/remote. | Med |
| Nasscom–Zinnov GCC Landscape 2026 | zinnov.com (GCC landscape 2026 report) | **Checked:** free PDF, 2,117 GCCs; whether it names companies wasn't confirmed. Pull a GCC list by hand once a year. | Med-high (manual) |
| Inc42 "Funding Galore" | inc42.com | **Checked:** weekly funding roundup; RSS unverified. Newly funded startups are likely hirers. | Med-high |
| Entrackr / YourStory funding news | entrackr.com, yourstory.com | Feeds unverified. | Med |
| Startup India (DPIIT) | startupindia.gov.in | **Checked:** no API; ~159k entities, mostly non-tech. | Low |
| Tracxn / Crunchbase | tracxn.com, crunchbase.com | Paid; use only with a subscription. | Med (paid) |
| r/developersIndia, Telegram channels | reddit.com, t.me | Reddit's API needs OAuth; Telegram channels are mostly reposts. | Low |

## 4. Government, PSU and research labs

C-DAC (Pune/Bengaluru/Noida centres; HPC, AI), ISRO, DRDO, C-DOT, NIC, National Career Service,
IISc/IIT project-staff pages: recruitment notices posted as HTML pages, no feeds found. Low value
for this search except C-DAC.

## What to integrate first

1. **LastRound ATS directory + Common Crawl lookups**: probe the slugs through the Greenhouse,
   Lever and Ashby APIs and keep boards with Bengaluru/NCR/Pune jobs. This grows the company list
   fastest, using adapters the tool already has.
2. **yc-oss `hiring.json`**, filtered to India, as a daily company-discovery feed.
3. **Himalayas** (`country=India`, keep the credit link) and **Remotive** (at most 4 fetches a day)
   as the cheapest new job sources.
4. **A weekly Inc42/Entrackr funding parse** plus a one-off GCC list from the Nasscom–Zinnov
   report (GCCs mostly use Workday, SuccessFactors or Eightfold).
5. **Leave out:** Wellfound (anti-bot protection), Cutshort job pages (blocked by robots.txt),
   Foundit (403), Google CSE (shutting down). Read Hirist's and Instahyre's terms before crawling
   their sitemaps.
