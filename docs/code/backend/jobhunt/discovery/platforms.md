# `backend/jobhunt/discovery/platforms.py`

**Source:** [platforms.py](../../../../../backend/jobhunt/discovery/platforms.py)
**In one sentence:** Pure pattern-matching rules that look at URLs seen on a careers site and say which job platform (ATS) the company uses and what its board identifier ("token") is.

## What it does

Most companies do not build their own job system; they use an ATS (applicant tracking system: the software companies use to post jobs and receive applications), such as Greenhouse, Lever or Workday. A careers page reveals its ATS through the URLs it links to, embeds in iframes, loads as scripts, or calls in the background. For example a link to `https://boards.greenhouse.io/acme` shows the company uses Greenhouse with board token `acme`. The adapter for that platform then needs only the token to fetch all jobs.

This module holds one regular-expression **rule** per known URL shape. `detect_signals` runs every rule against one URL and returns a **signal** (platform, token, URL, where it was seen). `rank_platforms` adds up signals, weighting stronger evidence more (a background network call the page really made counts 5, a script tag only 1), and returns platforms best first.

It also recognises external job boards (LinkedIn, Naukri, Indeed, Glassdoor, which must not be scraped under their terms of service; and Wellfound, Instahyre, Cutshort, iimjobs/hirist, Foundit) so a company whose only "careers" presence is such a board can be labelled `EXTERNAL_BOARD_ONLY`.

All functions are pure (no network, files or DB), which makes them easy to unit-test. A token is only reported when it literally appears in an observed URL; nothing is inferred from company names.

## Where it fits

- Used by [discover.py](../discover.md) (signal collection, ranking, adapter tag, canonical endpoint, board detection, CSV platform normalisation).
- Used by [discovery/browser.py](browser.md) and the browser route filter in discover.py (`is_forbidden_host`).
- Used by [discovery/probes.py](probes.md) (`canonical_api_endpoint`).
- Used by [tools/inspect_site.py](../tools/inspect_site.md) (`detect_signals`, `is_forbidden_host`).
- `ADAPTER_TAG` values are the adapter names in [adapters/registry.py](../adapters/registry.md); discovery stores them in `companies.adapter_tag`.

## Functions and classes

### `SOURCE_WEIGHT`
Evidence strength by where a URL was seen:

| Source | Weight | Meaning |
|---|---|---|
| `network` | 5 | the page actually called it (XHR/fetch/document request) |
| `navigated` | 5 | it is the page URL we ended up on |
| `iframe` | 4 | embedded frame |
| `csv_api_tested` | 4 | endpoint from the input CSV that answered |
| `link` | 3 | `<a href>` |
| `form` | 2 | form action |
| `html` | 2 | URL text found anywhere in the HTML (inline scripts, data attributes) |
| `script` | 1 | `<script src>` or a non-API network request |

Unknown sources count 1.

### `ADAPTER_TAG`
- Maps a platform display name to its adapter tag, e.g. `"Greenhouse" -> "greenhouse"`, `"Zoho Recruit" -> "zoho_recruit"`, `"SAP SuccessFactors" -> "successfactors"`, `"Custom (JSON API)" -> "custom_json"`, `"Custom (HTML)" -> "generic_browser"`. 37 entries.

### `NEEDS_NETWORK_CAPTURE`
- Platforms whose jobs API can only be found by watching the page's own background calls (no simple public URL pattern): Darwinbox, Keka, Kula, Zoho Recruit, SAP SuccessFactors, Oracle HCM, Phenom, Eightfold, Freshteam, TurboHire, RippleHire, iCIMS, Taleo, Avature, PyjamaHR, HROne, Klimb, Ceipal. Discovery follows extra links for these until it sees such a call.

### `_RESERVED_SEGMENTS`, `_SUBDOMAIN_STOP`
- Path segments that are never tokens (`embed`, `api`, `jobs`, `careers`, `en-us`, `static`, ...).
- Subdomains that are the vendor's own site, not a customer board (`www`, `help`, `blog`, `support`, `docs`, `status`, `app`, `api`, `cdn`, `static`).

### `class Rule` (frozen dataclass)
- `platform`, `pattern` (compiled, case-insensitive regex), `token` (function `(match, url) -> token or None`).

### Token helpers
- `_g(i)`: token = regex group `i`.
- `_rx(p)`: compile case-insensitive.
- `_workday_token(m, url)`: Workday token `"<tenant>.<wdN>.myworkdayjobs.com|<tenant>|<site>"`. Taken from a `/wday/cxs/<tenant>/<site>` API path if present, else from the first path segment after an optional locale like `/en-US/`. Reserved segments or a bare locale give no token.
- `_query_token(param, prefix_host=True)`: token from a query parameter, as `"host|value"` (or just the value).
- `SKIP = "__skip__"` and `_host(m, url)`: token = the host name, or `SKIP` when the first label is in `_SUBDOMAIN_STOP` (so the vendor's own website is not mistaken for a customer).
- `_sf_token(m, url)`: SuccessFactors `"host|<company query param>"`.
- `_oracle_token(m, url)`: Oracle HCM `"host|<site>"` from `/sites/<site>` or a `siteNumber=` parameter.

### `RULES`
Ordered list of rules. Token formats in short:

| Platform | URL shapes | Token |
|---|---|---|
| Greenhouse | `greenhouse.io/embed/job_board?for=X`, `boards-api.greenhouse.io/v1/boards/X`, `(job-)boards(.eu).greenhouse.io/X` | `X` |
| Lever | `jobs(.eu).lever.co/X`, `api(.eu).lever.co/v0/postings/X` | `X` |
| Ashby | `api.ashbyhq.com/posting-api/job-board/X`, `jobs.ashbyhq.com/X` | `X` |
| Workable | `apply.workable.com/api/vN/(widget/)accounts/X`, `apply.workable.com/X`, `X.workable.com` | `X` |
| SmartRecruiters | `api.smartrecruiters.com/v1/companies/X`, `(jobs|careers).smartrecruiters.com/X` | `X` |
| Workday | `T.wdN.myworkdayjobs.com/...`, `wdN.myworkdaysite.com/recruiting/T/S` | `host|tenant|site` |
| Darwinbox, Zoho Recruit, TurboHire, iCIMS, Taleo, Avature | their domain | host name |
| Keka, Freshteam, JazzHR (`applytojob.com`), Recruitee, Breezy HR, Teamtailor, Personio, BambooHR, Trakstar Hire (`hire.trakstar.com` / `recruiterbox.com`), Eightfold (`X.eightfold.ai`) | `X.<domain>` | `X` |
| Kula, Jobvite, Gem, CareerPuck, Recruiterflow | path segment | segment |
| SAP SuccessFactors | `*.successfactors.com/career?company=X` | `host|X`; `rmkcdn.successfactors.com` gives no token |
| Oracle HCM | `*.oraclecloud.com/hcmUI/CandidateExperience/.../sites/S` or `hcmRestApi/.../recruitingCE` | `host|S` |
| Eightfold on own domain | `/api/pcsx/search?...domain=D` or `/api/apply/v2/jobs?...domain=D` | `host|D` |
| RippleHire | `*.ripplehire.com?...token=X` | `host|X` |
| Phenom, PyjamaHR, Ceipal, HROne, Klimb | their domain | none (platform only) |

### `FORBIDDEN_BOARDS`, `OTHER_BOARDS`, `FORBIDDEN_HOSTS`, `is_forbidden_host(url) -> bool`
- Regexes for external boards. `is_forbidden_host` is true for any host ending in `linkedin.com`, `naukri.com`, `indeed.com`, `indeed.co.in`, `glassdoor.com` or `glassdoor.co.in`. Discovery, the browser and inspect tools never fetch those.

### `class Signal` (dataclass)
- `platform`, `token` (or `None`), `url`, `source`.

### `class PlatformCandidate` (dataclass)
- `platform`, `score` (sum of weights), `tokens` (token -> summed weight), `best_evidence` (the strongest signal, preferring one with a token).
- `token` (property): the token with the highest weight, or `None`.

### `_valid_token(platform, token) -> str | None`
- Drops tokens that are reserved words (e.g. `jobs`), except for platforms whose token is a host or a composite (`Workday`, `Darwinbox`, `Zoho Recruit`, `TurboHire`, `RippleHire`, `iCIMS`, `Taleo`, `Avature`, `SAP SuccessFactors`, `Oracle HCM`).

### `detect_signals(url, source) -> list[Signal]`
- Runs every rule; at most one signal per platform per URL (first matching rule wins); rules returning `SKIP` are ignored.

### `rank_platforms(signals) -> list[PlatformCandidate]`
- Sums weights per platform and per token; sorts by score, then by "has a token", best first.

### `detect_boards(urls) -> dict[str, str]`
- `{board name: first example URL}` for forbidden and other external boards found among the URLs.

### `normalize_csv_platform(value) -> str | None`
- Cleans the platform column of the input CSV: `unknown`/`not found`/`none`/empty become `None`; a few spellings are mapped to the canonical names (e.g. `zohorecruit` -> `Zoho Recruit`, `trakstar_hire (recruiterbox)` -> `Trakstar Hire`).

### `canonical_api_endpoint(platform, token) -> str | None`
- The public API URL an adapter would call, for the discovery report and probes:
  - Greenhouse `https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true`
  - Lever `https://api.lever.co/v0/postings/{token}?mode=json`
  - Ashby `https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true`
  - Workable `https://apply.workable.com/api/v1/widget/accounts/{token}`
  - SmartRecruiters `https://api.smartrecruiters.com/v1/companies/{token}/postings`
  - Workday `https://{host}/wday/cxs/{tenant}/{site}/jobs`
  - Anything else: `None`.

## Data in and out

- None: pure functions over strings.

## Gotchas and limits

- `detect_signals` calls each matching rule's token function twice (once to check for `SKIP`, once for the value). Harmless, since they are pure.
- The Workday regex only accepts `wd` + digits hosts; custom Workday domains are not recognised.
- Platforms with no token (Phenom, PyjamaHR, ...) depend on network capture to find a usable endpoint.
- EU hosts are matched for Greenhouse (`boards.eu.greenhouse.io`) and Lever (`jobs.eu.lever.co`), but `canonical_api_endpoint` always returns the global API host, so the probe of an EU-only board may fail.
