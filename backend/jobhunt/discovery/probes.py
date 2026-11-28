"""Confirm a detected board token against the platform's public API (one cheap request)."""

from __future__ import annotations

import json
from dataclasses import dataclass

from jobhunt.crawl.polite import PoliteClient, RobotsDisallowed
from jobhunt.discovery.jobjson import find_job_list, total_hint
from jobhunt.discovery.platforms import canonical_api_endpoint


@dataclass
class ProbeResult:
    ok: bool
    url: str | None
    job_count: int | None  # as reported by the API; None if not reported
    detail: str
    robots_blocked: bool = False


WORKDAY_BODY = {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}


async def probe_platform(client: PoliteClient, platform: str, token: str) -> ProbeResult | None:
    url = canonical_api_endpoint(platform, token)
    if url is None:
        return None
    try:
        if platform == "Workday":
            r = await client.post(url, json_body=WORKDAY_BODY)
        elif platform == "SmartRecruiters":
            r = await client.get(url + "?limit=1")
        else:
            r = await client.get(url)
    except RobotsDisallowed as e:
        return ProbeResult(False, url, None, e.reason, robots_blocked=True)
    except Exception as e:  # noqa: BLE001 - report every failure verbatim
        return ProbeResult(False, url, None, f"{type(e).__name__}: {e}")
    if r.status_code != 200:
        detail = f"HTTP {r.status_code}"
        if platform == "Workday" and r.status_code in (422, 500, 502, 503):
            detail += await _workday_maintenance_note(client, token)
        return ProbeResult(False, url, None, detail)
    try:
        data = r.json()
    except json.JSONDecodeError:
        return ProbeResult(False, url, None, "HTTP 200 but response is not JSON")

    count: int | None
    match platform:
        case "Greenhouse":
            count = len(data.get("jobs", []))
        case "Lever":
            count = len(data) if isinstance(data, list) else None
        case "Ashby" | "Workable":
            count = len(data.get("jobs", [])) if isinstance(data, dict) else None
        case "SmartRecruiters":
            count = data.get("totalFound")
        case "Workday":
            count = data.get("total")
        case _:
            count = None
    return ProbeResult(True, url, count, f"HTTP 200, {count} jobs reported")


async def _workday_maintenance_note(client: PoliteClient, token: str) -> str:
    """Only claim maintenance if the board page really redirects to Workday's maintenance page."""
    host, _tenant, site = token.split("|")
    try:
        page = await client.get(f"https://{host}/{site}", use_cache=False)
    except Exception:  # noqa: BLE001
        return ""
    if "maintenance" in page.url.lower() or "currently unavailable" in page.text[:5000].lower():
        return f" - Workday tenant showing maintenance page ({page.url}); retry later"
    return ""


async def test_endpoint(
    client: PoliteClient, url: str, method: str | None, body: str | None
) -> ProbeResult:
    """Test an API endpoint taken from the input CSV, exactly as written there."""
    method = (method or "GET").upper()
    json_body = None
    if method == "POST" and body:
        try:
            json_body = json.loads(body)
        except json.JSONDecodeError:
            return ProbeResult(False, url, None, "CSV request_body is not valid JSON")
    try:
        r = await client.request(method, url, json_body=json_body)
    except RobotsDisallowed as e:
        return ProbeResult(False, url, None, e.reason, robots_blocked=True)
    except Exception as e:  # noqa: BLE001
        return ProbeResult(False, url, None, f"{type(e).__name__}: {e}")
    if r.status_code != 200:
        return ProbeResult(False, url, None, f"HTTP {r.status_code}")
    try:
        data = r.json()
    except json.JSONDecodeError:
        return ProbeResult(False, url, None, "HTTP 200 but not JSON")
    found = find_job_list(data, url=url)
    total = total_hint(data)
    if not found:
        if isinstance(data, dict) and isinstance(data.get("jobs"), list) and not data["jobs"]:
            return ProbeResult(True, url, 0, "HTTP 200 JSON, empty jobs list")
        if isinstance(data, list) and not data:
            return ProbeResult(True, url, 0, "HTTP 200 JSON, empty list")
        return ProbeResult(False, url, None, "HTTP 200 JSON but no job-like list found")
    count = total if total is not None else len(found[1])
    return ProbeResult(True, url, count, f"HTTP 200 JSON, job list at {found[0]}, count={count}")
