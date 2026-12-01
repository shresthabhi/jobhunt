# `backend/jobhunt/adapters/oracle_hcm.py`

**Source:** [oracle_hcm.py](../../../../../backend/jobhunt/adapters/oracle_hcm.py)
**In one sentence:** Fetches jobs from Oracle HCM Recruiting Cloud career sites through their public REST API, filtered by country with the site's own location facet.

## What it does

Oracle HCM (Human Capital Management) Recruiting Cloud is an ATS (applicant tracking system: the software companies use to post jobs). Its "Candidate Experience" career sites are backed by a public REST API (a web address that returns JSON data). This adapter calls the job-requisition search endpoint, pages through results 100 at a time, then fetches one detail record per job for the full description.

To limit results to the countries in `config.yaml` (`scrape.countries`), it uses the API's LOCATIONS facet (a filter list the API returns alongside results). It looks for a facet value whose name is exactly the country (e.g. "India") and passes its id as `locationId`. Because the API returns only about the top 10 facet values, a country that is missing gets a second, targeted query that asks the API to search the facet values for that name. If the country still is not found, the adapter concludes the board has no jobs there.

## Where it fits

- Picked by [registry.py](registry.md) when `platform == "Oracle HCM"` and a host and site number can be found.
- Called by [scrape.py](../scrape.md); results stored by [storage.py](../storage.md).
- Uses `PoliteClient` ([crawl/polite.py](../crawl/polite.md)), shared parsers from [base.py](base.md), and `load_user_config` ([settings.py](../settings.md)).

## Functions and classes

### Constants
- `PAGE = 100`: list page size.
- `_API = "hcmRestApi/resources/latest"`.
- `_WORKPLACE_CODES`: `ORA_REMOTE` -> remote, `ORA_HYBRID` -> hybrid, `ORA_ON_SITE` -> onsite.

### `_host_site(company) -> (host, site) | None`
Takes `board_token` `"{host}|{siteNumber}"` (a vanity site code like "TejasNetworks" also works). Falls back to parsing `api_endpoint` (`https://{host}/hcmRestApi/...siteNumber={site}`).

### `class OracleHCMAdapter`
`name = "oracle_hcm"`; sets `last_note`.

#### `can_handle(company)`
`platform == "Oracle HCM"` and `_host_site` succeeds.

#### `async fetch_jobs(company, client) -> list[RawJob]`
- Inner `page(offset, extra)`: one list request; raises `AdapterError` on non-200 or when `items` is empty; returns `items[0]` (the search result object).
- Inner `all_pages(extra, first)`: pages by `offset += 100` until `TotalJobsCount` is reached or a page is empty.
- With countries configured: for each country, find its facet id (`_facet_id`) in the first response; if absent, run a targeted facet query; then fetch all pages with `locationId={id}`. Jobs from several countries are merged by `Id`.
- Without countries: fetch every page unfiltered.
- `last_note`, e.g. `"location facet India=57 of 912 on board"`, plus `"no location facet for [...] (no jobs there)"` when relevant.
- Then one detail request per job (`detail=True`); a failed detail leaves `detail=None` and the job is still returned.

#### `_facet_id(search, country) -> int | None` (static)
The `Id` of the `locationsFacet` entry whose `Name` equals the country (case-insensitive, trimmed).

#### `normalize(raw, company) -> Job`
Reads each field from the detail first, then the listing (`get()` helper). See mapping below.

## Data in and out

**Endpoints (GET, JSON)**
- List: `https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},facetsList=LOCATIONS,limit=100,offset={K},[locationId={id},][userTargetFacetName=LOCATIONS,userTargetFacetInputTerm={country},]sortBy=POSTING_DATES_DESC` -> `items[0].TotalJobsCount`, `requisitionList[]`, `locationsFacet[]`.
- Detail: `https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id="{Id}",siteNumber={site}` -> `items[0]`.
- Human job page (stored as `source_url`): `https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{Id}`.

**Field mapping**

| Job field | Source |
|---|---|
| `job_id` | `Id` |
| `role_title` | `Title` |
| `department` | `Department`, else `Organization` |
| `posted_date` / `_raw` | detail `ExternalPostedStartDate`, else listing `PostedDate` |
| `closing_date` / `_raw` | detail `ExternalPostedEndDate`, else listing `PostingEndDate` |
| `location_raw` | `PrimaryLocation` plus `secondaryLocations[].Name`, de-duplicated, joined with "; " |
| city/state/country | `parse_location`; country falls back to the 2-letter `PrimaryLocationCountry` if it is in the shared `COUNTRIES` table |
| `workplace_type` | `WorkplaceTypeCode` (ORA_ codes), else `WorkplaceType` text |
| `employment_type` | `JobSchedule`, else `JobType` |
| `description_html` | detail `ExternalDescriptionStr`, `ExternalResponsibilitiesStr`, `ExternalQualificationsStr`, `OrganizationDescriptionStr`, `CorporateDescriptionStr` joined in that order; else listing `ShortDescriptionStr` |
| `apply_url`, `source_url` | the Candidate Experience job page |

Left null: `team`, salary fields. Experience only via the shared text extraction in `finalize_job` ([base.py](base.md)).

## Gotchas and limits

- No page cap: paging runs until the reported total.
- A country is matched only by exact facet name; a board that names it differently ("IN", "Republic of India") would be reported as having no jobs there.
- Any non-200 on a list page fails the whole company; detail failures only lose that job's description.
- When filtering by country, the board's overall `TotalJobsCount` appears in the note for comparison only.
