# `backend/jobhunt/adapters/overrides.yaml`

**Source:** [overrides.yaml](../../../../../backend/jobhunt/adapters/overrides.yaml)
**In one sentence:** A hand-maintained list of corrections to what automatic discovery found about a company's job platform, each with written evidence for why it is right.

## What it does

Discovery (the automatic step that visits each company's careers page and works out which ATS, i.e. applicant tracking system, it uses) is right most of the time but not always. Common cases it gets wrong or cannot see:

- the careers page embeds another vendor's widget (CareerPuck showing a Greenhouse board, a Recruiterbox widget whose real client name differs);
- the company's own site is blocked for crawlers, but the same jobs are on a public ATS board;
- a platform tenant (a company's account on a shared platform such as Darwinbox) sits behind Cloudflare's bot wall, while the company's own site lists the same jobs and can be read with a [custom config](custom_configs/README.md);
- a Workday board refuses us with a bot check, while the employer's own careers site lists the same requisitions (Accenture, Deutsche Bank, HPE, Micron, NVIDIA and others);
- the company renamed or moved its site.

Each entry is keyed by the **exact company name** in the `companies` table and may set any of `platform`, `board_token`, `api_endpoint`, `careers_url`. Every entry also has an `evidence` text (not read by code) explaining what was checked and when, as required by the comment at the top of the file: "Each entry must say why."

[runner.py](runner.md)'s `company_ref` applies these values on top of the database values whenever an adapter-facing `CompanyRef` is built. A key that is present wins even if its value is `null`; that is how an entry clears a wrong `board_token`.

## Where it fits

- Read only by [runner.py](runner.md) (`overrides()`, cached once per process). Every caller of `company_ref` therefore sees the corrected values: [scrape.py](../scrape.md), [planner.py](../planner.md), [batching.py](../batching.md), [reports.py](../reports.md), [manual_import.py](../manual_import.md), [api/scrape_health.py](../api/scrape_health.md).
- The `platform` value decides which adapter's `can_handle` matches (see [registry.py](registry.md)); `board_token` format depends on the adapter (see each adapter's doc).
- Entries with `platform: Own site` usually point to a `custom_configs/{slug}.yaml` file that does the actual reading.
- The database is not changed by this file.

## Contents

At the time of writing there were 66 entries (more have been added since, including the eight companies moved off Workday on 2026-12-24), grouped in the file roughly by when they were added (original batch, "companies added beyond the original 500" on 2026-11-29, and a "Region triage" block dated 2026-12-01).

| `platform` set to | Entries |
|---|---|
| Own site (read via `custom_configs`) | 13 |
| Greenhouse | 11 |
| Zoho Recruit | 7 |
| Workday | 5 |
| Keka | 5 |
| Zwayam | 4 |
| Workable, PeopleStrong | 3 each |
| Ashby, SAP SuccessFactors | 2 each |
| Eightfold, Freshteam, Klimb, Phenom, GoHire, Darwinbox, JazzHR, PyjamaHR | 1 each |
| (no platform; only `board_token` corrected) | 3 (Exotel, FlexiLoans, Genrobotics) |

Examples:

- **TrueFoundry**: platform Greenhouse, token `truefoundry`. The careers page is a CareerPuck board whose API says the source is Greenhouse.
- **Exotel**: only `board_token: exotel`. Discovery captured the shared widget host name "app" instead of the client name.
- **Ecozen**: platform `Own site`, `board_token: null`. Darwinbox is behind Cloudflare for this crawler; the company's own careers page has the same jobs with JobPosting data, read via `custom_configs/ecozen.yaml`.
- **Tata 1mg**: platform Darwinbox, recorded as blocked (Cloudflare bot wall and single sign-on). The entry notes that no login or bypass is attempted.

## Data in and out

- **Format:** YAML mapping `{company name: {platform?, board_token?, api_endpoint?, careers_url?, evidence}}`.
- **Read by:** `runner.overrides()`. Changes need a process restart (API server or new scrape) to take effect because the file is cached.

## Gotchas and limits

- Keys must match the company name exactly (including punctuation such as "Coforge (including Encora and Cigniti)"). A typo silently does nothing.
- The `evidence` texts are dated observations, not live checks. For example, the NXP Semiconductors and Schneider Electric entries attribute an HTTP 422 from Workday to a Workday outage on 2026-11-28; treat such notes as what was believed at that date.
- Any other keys (only `evidence` today) are ignored by code.
