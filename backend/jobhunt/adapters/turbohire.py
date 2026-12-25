"""TurboHire career sites (https://{tenant}.turbohire.co).

The job API answers only with a token that the public careers page fetches for every visitor
(GET /api/token/noauth: no login, no key). A plain HTTP request for it is refused, so the page is
opened in our normal browser, fetches its own token, and the API is asked from inside that page.
The user approved using this token on 2026-12-25.

board_token: "{tenant}|{orgId}", or "{tenant}" (the org id is then looked up by tenant name).
List:   POST {api}/api/careerpagev2/filteredjobs?orgId={org}&pageType=0  {} -> {Total, Result[]}
        (every job in one reply; JobDescV2 is cut to 500 characters)
Detail: GET {api}/api/referraljobs?tkn={JobIdObfuscated}&fieldVisibility=CareerPage
{api} is the host the page itself talks to; it is not the same for every tenant.

Both replies also carry names and emails of recruiters and hiring managers: only the fields in
LIST_FIELDS / DETAIL_FIELDS are kept.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Protocol

from playwright.async_api import Error as PWError

from jobhunt.adapters.base import (
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    known_job,
    parse_date,
    parse_experience,
    parse_location,
)  # fmt: skip
from jobhunt.adapters.generic_browser import GenericBrowserAdapter, browser_user_agent
from jobhunt.crawl import progress
from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed

LIST_FIELDS = (
    "JobId", "JobIdObfuscated", "JobCode", "JobTitle", "Department", "UpdatedDate",
    "PublishedDate", "ExpiryDates", "Location", "Type", "Experience", "Skills", "JobDescV2",
)  # fmt: skip
DETAIL_FIELDS = ("JobDescription", "RolesAndResponsibilities", "Eligibility")
_TOKEN = re.compile(r"([\w-]+)(?:\|([0-9a-f-]{36}))?")
_ASK = """async ([url, token, body]) => {
  const r = await fetch(url, {
    method: body === null ? 'GET' : 'POST',
    headers: {Authorization: 'Bearer ' + token, 'Content-Type': 'application/json'},
    body: body === null ? undefined : JSON.stringify(body),
  });
  return [r.status, await r.text()];
}"""


class Session(Protocol):
    async def ask(self, path: str, body: dict | None = None) -> tuple[int, Any]:
        """(HTTP status, decoded JSON or None) of one API request made by the careers page."""
        ...


class _PageSession:
    def __init__(self, page, api: str, token: str, client: PoliteClient):
        self.page, self.api, self.token, self.client = page, api, token, client

    async def ask(self, path: str, body: dict | None = None) -> tuple[int, Any]:
        url = self.api + path
        await self.client.limiter.wait(url)
        status, text = await self.page.evaluate(_ASK, [url, self.token, body])
        try:
            return status, json.loads(text)
        except ValueError:
            return status, None


def _keep(record: dict, fields: tuple[str, ...]) -> dict:
    return {k: record[k] for k in fields if k in record}


def _addresses(value: Any) -> str | None:
    """Location is JSON text: [{"Address": "Office, City, State, India, (Site)"}]."""
    try:
        places = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return clean(value)
    out = [
        re.sub(r",?\s*\([^()]*\)\s*$", "", p.get("Address") or "").strip()
        for p in places or []
        if isinstance(p, dict)
    ]
    return "; ".join(dict.fromkeys(a for a in out if a)) or None


class TurboHireAdapter:
    name = "turbohire"
    # No recorded fixture: requests are made by a browser page, which ReplayClient can't replay.
    unverified_reason = "read inside a browser page; tests/test_turbohire.py uses a fake session"

    def __init__(self) -> None:
        self.last_note: str | None = None
        self.partial = False

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "TurboHire" and bool(_TOKEN.fullmatch(company.board_token or ""))

    @asynccontextmanager
    async def _session(self, client: PoliteClient, url: str) -> AsyncIterator[Session]:
        verdict = await client.robots.check(url)
        if not verdict.allowed:
            raise RobotsDisallowed(url, verdict.reason)
        browser = await GenericBrowserAdapter()._get_browser()
        ctx = await browser.new_context(
            user_agent=browser_user_agent(browser.version), locale="en-IN"
        )
        try:
            page = await ctx.new_page()
            await client.limiter.wait(url)
            try:
                async with page.expect_response(
                    lambda r: "/api/token/noauth" in r.url and r.request.method == "GET",
                    timeout=30_000,
                ) as waiting:
                    await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                response = await waiting.value
                token = (await response.json()).get("access_token") if response.ok else None
            except PWError as e:
                raise AdapterError(f"{url} did not fetch a visitor token: {e}"[:300]) from e
            if not token:
                raise AdapterError(f"HTTP {response.status} for the visitor token of {url}")
            yield _PageSession(page, response.url.split("/api/")[0], token, client)
        finally:
            await ctx.close()

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        tenant, org = _TOKEN.fullmatch(company.board_token or "").groups()  # type: ignore[union-attr]
        site = f"https://{tenant}.turbohire.co"
        start = f"{site}/dashboardv2?orgId={org}&type=0" if org else f"{site}/"
        out: list[RawJob] = []
        failed = 0
        async with self._session(client, start) as session:
            if not org:
                status, data = await session.ask(f"/api/publicorganizations?accountName={tenant}")
                data = data if status == 200 and isinstance(data, dict) else {}
                if data.get("IsCareerPagePublished") is False:
                    raise AdapterError(f"{tenant} has not published its TurboHire careers page")
                org = data.get("OrgID")
                if not org:
                    raise AdapterError(f"no organisation id for {tenant} (HTTP {status})")
            progress.stage("fetching job list")
            path = f"/api/careerpagev2/filteredjobs?orgId={org}&pageType=0"
            status, data = await session.ask(path, {})
            if status != 200 or not isinstance((data or {}).get("Result"), list):
                raise AdapterError(f"HTTP {status} from the TurboHire job list of {tenant}")
            items = {j["JobId"]: _keep(j, LIST_FIELDS) for j in data["Result"] if j.get("JobId")}
            total = data.get("Total")
            for n, (jid, item) in enumerate(items.items(), 1):
                url = f"{site}/job/publicjobs/{jid}"
                if jid in company.known_ids:  # description stored: no detail request
                    out.append(known_job(jid, url, item))
                    continue
                detail = None
                if failed < 3 and item.get("JobIdObfuscated"):  # refused or down: stop asking
                    progress.stage(f"fetching job {n}/{len(items)}")
                    status, full = await session.ask(
                        f"/api/referraljobs?tkn={item['JobIdObfuscated']}"
                        "&fieldVisibility=CareerPage"
                    )
                    if status == 200 and isinstance(full, dict):
                        detail = _keep(full, DETAIL_FIELDS)
                    else:
                        failed += 1
                out.append(
                    RawJob(
                        source_id=jid,
                        source_url=url,
                        listing=item,
                        detail=detail,
                        listing_only=detail is None,
                    )
                )
        self.partial = isinstance(total, int) and total != len(items)
        self.last_note = f"{len(items)} jobs (site total {total})"
        if failed:
            self.last_note += f"; {failed} job pages failed"
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        it, dt = raw.listing, raw.detail or {}
        parts = [dt[k] for k in DETAIL_FIELDS if html_to_text(dt.get(k))]
        html = "\n".join(parts) or None
        text = html_to_text(html)
        if text and text.strip(" .").lower() in ("na", "n/a"):  # typed to get past the form
            html = text = None
        loc = parse_location(_addresses(it.get("Location")))
        loc.country = loc.country or company.default_country
        years = it.get("Experience") or {}
        lo, hi = years.get("MinExp"), years.get("MaxExp")
        raw_years = None
        if lo or hi:  # 0-0 is the form's untouched default
            raw_years, lo, hi = parse_experience(structured=(lo, hi))
        else:
            lo = hi = None
        expiry = (it.get("ExpiryDates") or {}).get("CAREERPAGE")
        return Job(
            job_id=raw.source_id,
            company_name=company.name,
            role_title=clean(it.get("JobTitle")),
            department=clean(it.get("Department")),
            posted_date=parse_date(it.get("PublishedDate")),
            posted_date_raw=clean(it.get("PublishedDate")),
            closing_date=parse_date(expiry),
            closing_date_raw=clean(expiry),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            experience_raw=raw_years,
            experience_min_years=lo,
            experience_max_years=hi,
            description_html=html,
            description_text=text,
            apply_url=raw.source_url,
            source_platform="TurboHire",
            source_url=raw.source_url,
        )
