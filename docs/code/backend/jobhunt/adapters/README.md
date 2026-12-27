# `backend/jobhunt/adapters/`

**Source folder:** [backend/jobhunt/adapters/](../../../../../backend/jobhunt/adapters/)
**In one sentence:** One "adapter" per job platform: small modules that each know how to fetch a company's job postings from one kind of site and convert them into a single shared format.

## What this folder is for

Companies publish jobs through many different ATSs (applicant tracking systems: the software companies use to post jobs, such as Greenhouse, Workday or Keka), or on their own websites. Each ATS has its own API or page layout. An **adapter** hides those differences: whatever the source, it returns the same `Job` record with the same fields.

The rest of the system (scraping, storage, the API) never needs to know how a particular site works. It only asks the registry "which adapter handles this company?" and then calls that adapter's two methods.

## The adapter pattern

The data model and contract live in [base.py](base.md). The flow for one company is:

1. **Company → `CompanyRef`.** [runner.py](runner.md) turns the database `Company` row into a `CompanyRef` (name, slug, platform, board token, URLs), applying hand-written fixes from [overrides.yaml](overrides.md).
2. **Pick an adapter.** [registry.py](registry.md) imports every module in this folder automatically and keeps one instance of each adapter class, sorted by an optional `priority` (platform adapters 0, config-driven `custom_json` / `html_cards` / `html_table` 5, `generic_browser` 10; ties in alphabetical module order). `adapter_for(ref)` returns the first adapter whose `can_handle(ref)` is true. Platform adapters usually check `ref.platform == "X"` and that a `board_token` exists; config-driven adapters check that `custom_configs/{slug}.yaml` exists with their `type:`.
3. **Fetch: `CompanyRef` → list of `RawJob`.** `await adapter.fetch_jobs(ref, client)` does all network work through the polite HTTP client ([crawl/polite.py](../crawl/polite.md): robots.txt, per-host rate limits, caching). Each `RawJob` holds the source data unchanged (`listing`, optional `detail`, optional `page_html`, `attachments`), so it can be saved as `raw_response.json`.
4. **Normalise: `RawJob` → `Job`.** `adapter.normalize(raw, ref)` maps source fields to `Job` fields with the shared parsers in [base.py](base.md) (`parse_date`, `parse_location`, `normalize_employment_type`, `parse_experience`, `parse_salary_text`, `html_to_text`, ...). No network here.
5. **Finalise.** [scrape.py](../scrape.md) wraps every result in `finalize_job(...)`, which applies the same clean-up to all adapters: decode HTML entities in short text fields, look for years of experience in the title/description if the adapter found none, derive plain text from HTML, and guess workplace type from location/title words.
6. **Store.** [storage.py](../storage.md) writes the jobs to the `jobs` table and per-job folders.

The guiding rule (stated at the top of [base.py](base.md)): **a field is filled only when the source states it clearly.** Nothing is estimated, so empty fields are common and meaningful.

### Errors and partial results

- `AdapterError("reason")` means the company could not be fetched this run. [scrape.py](../scrape.md) records the reason and saves nothing for that company. Several adapters raise it with "(partial)" in the message when they could only get part of a list: they prefer failing to saving an incomplete list.
- An adapter can instead set the attribute **`partial = True`** after `fetch_jobs`. Its jobs are saved, but [storage.py](../storage.md) does not mark missing jobs as closed, because the list may be incomplete. [smartrecruiters.py](smartrecruiters.md) is always partial; `workday`, `custom_json`, `html_cards` and `generic_browser` set it when a run hits a limit or some pages fail.
- `RawJob.listing_only = True` marks a job whose detail was deliberately skipped (incremental runs); storage then only marks it as seen and keeps the stored fields.
- An optional **`last_note`** string is shown in run reports (e.g. "12 of 40 advertised jobs reachable").
- Storage separately refuses to close jobs if a fetch suddenly returns less than half of the previously active jobs.

### Adding an adapter

Add a module with a class that has `name`, `can_handle`, `fetch_jobs` and `normalize`. The registry picks it up automatically. Record a test fixture with [record_fixture.py](record_fixture.md).

## Files

### Framework and tools

| File | Summary |
|---|---|
| [__init__.py](__init__.md) | Marks the folder as a package; docstring only. |
| [base.py](base.md) | Shared data model (`CompanyRef`, `RawJob`, `Job`), the adapter contract, and all shared field parsers plus `finalize_job`. |
| [registry.py](registry.md) | Auto-discovers adapter classes, orders them by priority, and picks the adapter for a company. |
| [runner.py](runner.md) | Builds a `CompanyRef` from a database company, applying `overrides.yaml`. |
| [overrides.yaml](overrides.md) | Hand-checked corrections to discovered platform / board token / URLs, each with evidence. |
| `paused.yaml` | Companies not scraped for now and left out of matching, each with a reason. See [missing descriptions](../../../../improvement/missing-descriptions.md). |
| [custom_configs/](custom_configs/README.md) | Per-company YAML configs for the config-driven adapters (`json`, `cards`, `table`, `browser`). |
| [schema_org.py](schema_org.md) | Helper (not an adapter): extracts schema.org `JobPosting` data (JSON-LD, then microdata) from a page. |
| [record_fixture.py](record_fixture.md) | Dev command: record a live adapter run as an offline test fixture, or rebuild its expected result. |
| [gen_browser_configs.py](gen_browser_configs.md) | Dev command: draft `type: browser` configs from pages cached during discovery. |

### Platform adapters (priority 0)

| File | Summary |
|---|---|
| [ashby.py](ashby.md) | Ashby public posting API, one call, includes compensation. |
| [darwinbox.py](darwinbox.md) | Darwinbox candidate portals: paged job list API plus per-job detail. |
| [eightfold.py](eightfold.md) | Eightfold AI career sites via the PCSX search and position-details API. |
| [freshteam.py](freshteam.md) | Freshteam careers sites: HTML job list plus JobPosting JSON-LD on each job page. |
| [gem.py](gem.md) | Gem public job-board API, one call with full content. |
| [greenhouse.py](greenhouse.md) | Greenhouse public board API, one call with full content. |
| [jazzhr.py](jazzhr.md) | JazzHR `applytojob.com` sites: HTML job list plus each job page. |
| [keka.py](keka.md) | Keka Hire portals: one API call for all active jobs; salary kept only if the portal shows it. |
| [klimb.py](klimb.md) | Klimb career sites: public JSON with "load more" paging. |
| [kula.py](kula.md) | Kula boards: reads the job list embedded in the Next.js page (the API is robots-disallowed). |
| [lever.py](lever.md) | Lever public postings API, paged 100 at a time. |
| [oracle_hcm.py](oracle_hcm.md) | Oracle HCM Recruiting Cloud (Candidate Experience) REST API. |
| [peoplestrong.py](peoplestrong.md) | PeopleStrong candidate portals: paged job list plus detail; internal fields deliberately ignored. |
| [phenom.py](phenom.md) | Phenom People career sites: JSON embedded in server-rendered search and job pages. |
| [pyjamahr.py](pyjamahr.md) | PyjamaHR public career API, paged, plus per-job description. |
| [recruiterbox.py](recruiterbox.md) | Trakstar Hire (formerly Recruiterbox) public openings API, paged 50 at a time. |
| [recruiterflow.py](recruiterflow.md) | Recruiterflow pages: job list embedded as `window.jobsList`, plus JSON-LD on each job page. |
| [ripplehire.py](ripplehire.md) | RippleHire career-site endpoints: paged job search plus job detail. |
| [smartrecruiters.py](smartrecruiters.md) | SmartRecruiters via public careers pages only (API is robots-disallowed); always partial. |
| [successfactors.py](successfactors.md) | SAP SuccessFactors Recruiting Marketing career sites, server-rendered HTML. |
| [tech_mahindra.py](tech_mahindra.md) | Tech Mahindra: job pages that open only through the list's form. |
| [turbohire.py](turbohire.md) | TurboHire careers pages: opened in our browser, whose visitor token the job API needs. |
| [workable.py](workable.md) | Workable widget list plus v2 job detail per job. |
| [workday.py](workday.md) | Workday CXS API; incremental (re-fetches details only for recent or unknown jobs). |
| [zoho_recruit.py](zoho_recruit.md) | Zoho Recruit career sites: job list embedded in the page. |
| [zwayam.py](zwayam.md) | Zwayam career sites via the public `public.zwayam.com/jobs/search` API. |

### Config-driven and fallback adapters

| File | Priority | Summary |
|---|---|---|
| [custom_json.py](custom_json.md) | 5 | Reads a company's own JSON API (or JSON embedded in a page) as described by a `type: json` config. |
| [html_cards.py](html_cards.md) | 5 | Reads jobs listed as HTML cards, per a `type: cards` config. |
| [html_table.py](html_table.md) | 5 | Reads a server-rendered HTML table of openings, per a `type: table` config. |
| [generic_browser.py](generic_browser.md) | 10 | Last resort: finds job links on a (optionally browser-rendered) page per a `type: browser` config and reads each job page. |
