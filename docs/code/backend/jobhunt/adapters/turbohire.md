# `backend/jobhunt/adapters/turbohire.py`

**Source:** [turbohire.py](../../../../../backend/jobhunt/adapters/turbohire.py)
**In one sentence:** Reads a company's TurboHire careers page (`https://{tenant}.turbohire.co`) by opening it in our browser and asking its job API from inside the page.

## What it does

TurboHire's job API needs a token. The public careers page fetches one for every visitor, with no login or key. A plain HTTP request for that token is refused, so the adapter opens the page in the project's own browser (which names itself as jobhunt), waits for the page to fetch its token, and sends the job requests from that page. Using this token was approved on 2026-12-25; it does not extend to other sites.

The replies also contain names and emails of recruiters and hiring managers. Only the fields in `LIST_FIELDS` and `DETAIL_FIELDS` are kept.

## Settings

`platform: TurboHire` and `board_token: "{tenant}|{orgId}"` in [overrides.yaml](overrides.md). With only `"{tenant}"`, the org id is looked up by name on each run. `default_country` fills the country when a job only says something like "Head Office".

## Steps

1. Open the page and wait up to 30 s for its token. No token raises `AdapterError`.
2. `POST {api}/api/careerpagev2/filteredjobs?orgId={org}&pageType=0` returns every job at once. `{api}` is the host the page itself uses.
3. `GET {api}/api/referraljobs?tkn={JobIdObfuscated}&fieldVisibility=CareerPage` for each job without stored text. After 3 failures it stops asking and keeps the list data.
4. The result is partial when the number of jobs differs from the site's `Total`.

"NA" as a description and 0–0 years of experience are form placeholders, so they are stored as empty.

It has no recorded fixture, because the requests are made by a browser page. [test_turbohire.py](../../../../../backend/tests/test_turbohire.py) uses a fake page session. The scheduler runs it in the slow lane.
