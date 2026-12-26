"""Workday CXS API.

List:   POST https://{host}/wday/cxs/{tenant}/{site}/jobs  {"appliedFacets", "limit"<=20, "offset"}
Detail: GET  https://{host}/wday/cxs/{tenant}/{site}{externalPath}  -> jobPostingInfo

Country filter (config.yaml scrape.countries): a country facet if the board has one, otherwise
the location facet values that name the country (or, for India, a known Indian city). Some boards
reject a filter with HTTP 422; then the next variant is tried, and finally no filter, keeping only
postings whose listing location names a wanted country/city (as the old career_job_monitor did).

Page through listings for closure tracking, then fetch missing details within the configured
posting window. A failed page leaves a partial snapshot. Listing data is kept when a detail
request fails or is skipped.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx

from jobhunt.adapters.base import (
    INDIAN_CITIES,
    AdapterError,
    CompanyRef,
    Job,
    RawJob,
    clean,
    html_to_text,
    normalize_employment_type,
    normalize_workplace,
    parse_date,
    parse_location,
)  # fmt: skip
from jobhunt.crawl import cooldowns
from jobhunt.crawl.polite import CachedResponse, PoliteClient
from jobhunt.settings import get_settings, load_user_config
from jobhunt.util import utcnow

log = logging.getLogger(__name__)
PAGE = 20
BOT_CHECK = "bot check"  # in the error text; planner.py treats these as the host's state
FILTER_MEMORY = timedelta(days=7)  # then the board's facets are read again (new cities)
PAGING_RETRY_NOTE = "listing pagination incomplete"
# When scrape.workday_detail_days is null: jobs up to RECENT_DAYS old, or CATCH_UP_DAYS after more
# than RECENT_DAYS without a successful run (those jobs would otherwise never get their text).
RECENT_DAYS = 7
CATCH_UP_DAYS = 30
_POSTED_AGO = re.compile(r"(?:posted )?(\d+)(\+)?\s+days?\s+ago", re.I)
_REQ_ID = re.compile(r"_([A-Za-z0-9_-]+?)(?:-\d)?$")
_DETAIL_STOP_STATUSES = {401, 403, 429, 503}


def _http_error(r: CachedResponse, what: str) -> AdapterError:
    if r.challenged:
        return AdapterError(f"{BOT_CHECK} (HTTP {r.status_code}) from {what}; not bypassed")
    return AdapterError(f"HTTP {r.status_code} from {what}")


def _filters_path():
    return get_settings().data_dir / "scrape" / "workday_filters.json"


def _load_filters() -> dict:
    try:
        d = json.loads(_filters_path().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def remembered_filter(base: str, countries: list[str], now: datetime) -> tuple[dict, str] | None:
    """The country filter that worked for this board, so a run needs one listing request to
    start instead of two (read the facets, then filter)."""
    f = _load_filters().get(base)
    try:
        if f["countries"] == countries and now - datetime.fromisoformat(f["at"]) < FILTER_MEMORY:
            return f["applied"], f["note"]
    except (KeyError, TypeError, ValueError):
        pass
    return None


def remember_filter(
    base: str, countries: list[str], applied: dict | None, note: str, now: datetime
) -> None:
    d = _load_filters()
    d.pop(base, None)
    if applied:
        d[base] = {"countries": countries, "applied": applied, "note": note,
                   "at": now.isoformat(timespec="seconds")}  # fmt: skip
    p = _filters_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1, sort_keys=True))
        tmp.replace(p)
    except OSError:
        log.exception("could not store the Workday filter for %s", base)


def _location_rx(countries: list[str]) -> re.Pattern | None:
    if not countries:
        return None
    words = [c.lower() for c in countries]
    if "india" in [c.lower() for c in countries]:
        words += [c.lower() for c in INDIAN_CITIES]
    return re.compile(r"\b(" + "|".join(map(re.escape, words)) + r")\b", re.I)


def _listing_matches(p: dict, rx: re.Pattern | None) -> bool:
    """Keep a posting when the listing names a wanted place, or does not say ('3 Locations')."""
    if rx is None:
        return True
    text = f"{p.get('locationsText') or ''} {p.get('externalPath') or ''}".replace("-", " ")
    if rx.search(text):
        return True
    return bool(re.match(r"\s*\d+\s+locations?\b", p.get("locationsText") or "", re.I))


def _req_id(p: dict) -> str | None:
    """The requisition id from the listing (what jobPostingInfo.jobReqId holds).

    Usually bulletFields[0], and the URL ends in "_<id>" or "_<id>-<n>"; when bulletFields
    doesn't match the URL tail, the tail after the last "_" is used (minus a "-<n>" suffix
    only if that suffix is not part of the id itself)."""
    path = p.get("externalPath") or ""
    tail = path.rsplit("/", 1)[-1]
    for bf in p.get("bulletFields") or []:
        if bf and re.search(rf"_{re.escape(bf)}(?:-\d+)?$", tail):
            return bf
    if m := _REQ_ID.search(tail):
        return m.group(1)
    return (p.get("bulletFields") or [None])[0] or path or None


def _posted_age_days(p: dict) -> int | None:
    """Age from the listing's postedOn ("Posted Today", "Posted 3 Days Ago", "Posted 30+ Days
    Ago"); "30+" counts as 31 so it falls outside a 30-day window. None if not parseable."""
    text = (clean(p.get("postedOn")) or "").lower()
    if text in {"today", "posted today"}:
        return 0
    if text in {"yesterday", "posted yesterday"}:
        return 1
    if m := _POSTED_AGO.fullmatch(text):
        return int(m.group(1)) + bool(m.group(2))
    return None


def _posted(p: dict, observed: date, today: date) -> tuple[date | None, int | None]:
    """(posting date, age in days today) of a listing read on `observed`; "30+" has no exact date."""
    age = _posted_age_days(p)
    posted_on = clean(p.get("postedOn"))
    posted = parse_date(posted_on)
    if age is not None:
        if "+" not in (posted_on or ""):
            posted = observed - timedelta(days=age)
        return posted, age + (today - observed).days
    return posted, (today - posted).days if posted is not None else None


def _listing_date(response: CachedResponse, today: date) -> date:
    """Anchor relative posting labels to the original response date, including cache hits."""
    try:
        return min(parsedate_to_datetime(response.headers.get("date", "")).date(), today)
    except (TypeError, ValueError, OverflowError):
        return today


def _list_payload(response: CachedResponse) -> dict:
    payload = response.json()
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("total"), int)
        or payload["total"] < 0
        or not isinstance(payload.get("jobPostings"), list)
        or not all(isinstance(posting, dict) for posting in payload["jobPostings"])
    ):
        raise ValueError("unexpected Workday listings response")
    return payload


def detail_window(last_success_at: datetime | None, now: datetime) -> int | None:
    """Days of postings to fetch details for; None = everything (no successful run yet)."""
    if last_success_at is None:
        return None
    return RECENT_DAYS if now - last_success_at <= timedelta(days=RECENT_DAYS) else CATCH_UP_DAYS


def _facet_candidates(facets: list[dict], countries: list[str]) -> list[tuple[dict, str]]:
    """Filters to try, best first: [(appliedFacets, note), ...]."""
    out = []
    while True:
        applied, note = _facet_filter(facets, countries, skip=[a for a, _ in out])
        if not applied:
            return out
        out.append((applied, note))


def _facet_filter(
    facets: list[dict], countries: list[str], skip: list[dict] | None = None
) -> tuple[dict, str]:
    """Return (appliedFacets, note); variants listed in `skip` are not returned again."""
    skip = skip or []
    if not countries:
        return {}, "no country filter configured"
    wanted = [c.lower() for c in countries]
    country_rx = re.compile(r"\b(" + "|".join(map(re.escape, wanted)) + r")\b", re.I)
    city_rx = (
        re.compile(r"\b(" + "|".join(map(re.escape, INDIAN_CITIES)) + r")\b", re.I)
        if "india" in wanted
        else None
    )

    def flat(fs):
        for f in fs:
            for v in f.get("values", []):
                if "values" in v:
                    yield from flat([v])
                else:
                    yield f.get("facetParameter"), v

    values = list(flat(facets))
    country_vals = [
        (p, v) for p, v in values
        if p and "country" in p.lower() and (v.get("descriptor") or "").lower() in wanted
    ]  # fmt: skip
    if country_vals:
        out: dict[str, list[str]] = {}
        for p, v in country_vals:
            out.setdefault(p, []).append(v["id"])
        if out not in skip:
            return out, f"country facet {list(out)}"
    loc_vals = [
        (p, v) for p, v in values
        if p and "location" in p.lower() and v.get("id")
        and (country_rx.search(v.get("descriptor") or "")
             or (city_rx and city_rx.search(v.get("descriptor") or "")))
    ]  # fmt: skip
    if loc_vals:
        out = {}
        for p, v in loc_vals:
            out.setdefault(p, []).append(v["id"])
        n = sum(len(x) for x in out.values())
        if out not in skip:
            return out, f"{n} location facet values matching {countries}"
        # one location facet parameter at a time (boards reject some parameters)
        for param in out:
            single = {param: out[param]}
            if single not in skip:
                return single, f"{len(out[param])} {param} facet values matching {countries}"
    return {}, f"no usable facet for {countries}"


class WorkdayAdapter:
    name = "workday"

    def __init__(self) -> None:
        self.last_note: str | None = None

    def can_handle(self, company: CompanyRef) -> bool:
        return company.platform == "Workday" and bool(company.board_token)

    async def fetch_jobs(self, company: CompanyRef, client: PoliteClient) -> list[RawJob]:
        host, tenant, site = company.board_token.split("|")
        base = f"https://{host}/wday/cxs/{tenant}/{site}"
        config = load_user_config().get("scrape") or {}
        countries = config.get("countries") or []
        now = utcnow()
        today = now.date()
        self.partial = False
        self.last_note = None
        notes: list[str] = []

        def page_body(offset: int, facets: dict) -> dict:
            return {"appliedFacets": facets, "limit": PAGE, "offset": offset, "searchText": ""}

        async def page(offset: int, facets: dict, *, use_cache: bool = True):
            return await client.post(
                f"{base}/jobs",
                json_body=page_body(offset, facets),
                use_cache=use_cache,
                retry_on_throttle=False,
            )

        applied: dict = {}
        first: dict = {}
        if known := remembered_filter(base, countries, now):
            r = await page(0, known[0])
            if r.status_code == 200:
                try:
                    first = _list_payload(r)
                except ValueError as e:
                    raise AdapterError(
                        f"invalid filtered response from POST {base}/jobs: {e}"
                    ) from e
            elif r.status_code not in (400, 422):
                raise _http_error(r, f"filtered POST {base}/jobs")
            if first.get("total"):
                applied, first_response = known[0], r
                notes.append(f"{known[1]} (remembered)")
            else:  # rejected, or empty: the facet ids may have changed, so read them again
                remember_filter(base, countries, None, "", now)
        candidates: list[tuple[dict, str]] = []
        if not applied:
            r = await page(0, {})
            if r.status_code != 200:
                raise _http_error(r, f"POST {base}/jobs")
            try:
                first = _list_payload(r)
            except ValueError as e:
                raise AdapterError(f"invalid listings response from POST {base}/jobs: {e}") from e
            first_response = r
            candidates = _facet_candidates(first.get("facets") or [], countries)
        for cand, note in candidates:
            rf = await page(0, cand)
            if rf.status_code == 200:
                try:
                    first = _list_payload(rf)
                except ValueError as e:
                    raise AdapterError(
                        f"invalid filtered response from POST {base}/jobs: {e}"
                    ) from e
                applied, first_response = cand, rf
                notes.append(note)
                remember_filter(base, countries, cand, note, now)
                break
            if rf.status_code not in (400, 422):
                raise _http_error(rf, f"filtered POST {base}/jobs")
            notes.append(f"filter rejected (HTTP {rf.status_code}): {note}")
        local_rx = None if applied else _location_rx(countries)
        if not applied:
            notes.append("no filter; matched listing locations locally" if countries else
                         "no country filter configured")  # fmt: skip

        total = first["total"]
        observed = _listing_date(first_response, today)
        postings = {}

        def posting_key(posting: dict) -> str | None:
            return _req_id(posting) or posting.get("externalPath")

        def add_postings(batch: list, listed_on: date) -> int:
            before = len(postings)
            for posting in batch:
                if key := posting_key(posting):
                    postings.setdefault(key, (posting, listed_on))
            return len(postings) - before

        add_postings(first["jobPostings"], observed)
        cached_pages = int(first_response.from_cache)
        fresh_pages = int(not first_response.from_cache)
        offset = PAGE
        snapshot_changed = False
        detail_stop: str | None = None
        while offset < total:
            try:
                rn = await page(offset, applied)
                if rn.status_code != 200:
                    raise AdapterError(f"HTTP {rn.status_code}")
                data = _list_payload(rn)
                batch = data["jobPostings"]
                if data["total"] not in (0, total):
                    snapshot_changed = True
                    raise AdapterError(f"advertised count changed from {total} to {data['total']}")
            except (httpx.TransportError, AdapterError, ValueError) as e:
                detail_stop = f"paging failed: {e}"
                notes.append(f"stopped paging at {offset}/{total}: {e}")
                self.partial = True
                break
            cached_pages += int(rn.from_cache)
            fresh_pages += int(not rn.from_cache)
            if not add_postings(batch, _listing_date(rn, today)):
                notes.append(f"no new requisitions at offset {offset}")
                detail_stop = "paging returned no new requisitions"
                self.partial = True
                snapshot_changed = True
                break
            offset += PAGE
        if len(postings) != total:
            self.partial = True
            if offset >= total:
                snapshot_changed = True
        if not self.partial and cached_pages and fresh_pages:
            try:
                check = await page(0, applied, use_cache=False)
                if check.status_code != 200:
                    raise AdapterError(f"HTTP {check.status_code}")
                latest = _list_payload(check)
                if latest["total"] != total or list(
                    map(posting_key, latest["jobPostings"])
                ) != list(map(posting_key, first["jobPostings"])):
                    snapshot_changed = True
                    raise AdapterError("the first page changed during the resume")
            except (httpx.TransportError, AdapterError, ValueError) as e:
                self.partial = True
                detail_stop = f"paging recheck failed: {e}"
                notes.append(detail_stop)
                if not snapshot_changed:
                    # Force the next resume to recheck the first page before trusting the total.
                    client.discard_cached_post(f"{base}/jobs", page_body(offset - PAGE, applied))
        if cached_pages:
            notes.append(f"reused {cached_pages} cached listing pages")
        if snapshot_changed:
            # A changing board invalidates all offsets in this listing snapshot.
            for stale_offset in range(0, max(1, min(total, offset + PAGE)), PAGE):
                client.discard_cached_post(f"{base}/jobs", page_body(stale_offset, applied))
        if self.partial:
            notes.append(PAGING_RETRY_NOTE)
        listed = len(postings)
        matched = [(p, seen) for p, seen in postings.values() if _listing_matches(p, local_rx)]

        if detail_stop is None and cooldowns.key(base) in cooldowns.active():
            detail_stop = "host cooldown"
        window = config.get("workday_detail_days")
        if window is None:
            window = detail_window(company.last_success_at, now)
        notes.append("first run: details for all jobs" if window is None else
                     f"details for jobs posted in the last {window} days or with unknown age")  # fmt: skip
        out = []
        skipped_known = skipped_old = caught_up = 0
        catch_up = int(config.get("workday_catch_up_per_run") or 0)
        dated = [(p, *_posted(p, observed, today)) for p, observed in matched]
        # Newest first: when the site stops us part-way, the jobs left without text are the oldest.
        # Unknown ages come after the window (they are asked for too) and before the older jobs.
        unknown_age = float("inf") if window is None else window + 0.5
        dated.sort(key=lambda x: unknown_age if x[2] is None else x[2])
        for p, posted, age in dated:
            path = p.get("externalPath")
            detail = None
            jid = _req_id(p)
            if jid in company.known_ids:
                skipped_known += 1
                path = None
            elif window is not None and age is not None and age > window:
                # too old for the window but still without text: a few per run, newest first
                if path and detail_stop is None and caught_up < catch_up:
                    caught_up += 1
                else:
                    skipped_old += 1
                    path = None
            if path and detail_stop is None:
                try:
                    d = await client.get(f"{base}{path}", detail=True, retry_on_throttle=False)
                    if d.status_code == 200:
                        data = d.json()
                        info = data.get("jobPostingInfo") if isinstance(data, dict) else None
                        if isinstance(info, dict) and info:
                            detail = data
                    elif d.status_code in _DETAIL_STOP_STATUSES:
                        detail_stop = f"HTTP {d.status_code}"
                except (httpx.TransportError, ValueError) as e:
                    detail_stop = f"detail request failed: {e}"
            info = (detail or {}).get("jobPostingInfo") or {}
            url_path = p.get("externalPath")
            out.append(
                RawJob(
                    source_id=info.get("jobReqId") or jid,
                    source_url=info.get("externalUrl")
                    or (f"https://{host}/{site}{url_path}" if url_path else None),
                    listing=p,
                    detail=detail,
                    listing_only=detail is None,
                    listing_posted_date=posted,
                )
            )
        without = sum(1 for x in out if x.detail is None) - skipped_known - skipped_old
        notes.append(f"{total} jobs listed, {listed} fetched, {len(out)} kept")
        if skipped_known or skipped_old:
            notes.append(f"details skipped: {skipped_known} already stored, "
                         f"{skipped_old} older than {window} days")  # fmt: skip
        if caught_up:
            notes.append(f"{caught_up} older jobs asked for their missing text")
        if without > 0:
            notes.append(f"{without} without details ({detail_stop or 'detail request failed'})")
        self.last_note = "; ".join(notes)
        return out

    def normalize(self, raw: RawJob, company: CompanyRef) -> Job:
        p = raw.listing
        info = (raw.detail or {}).get("jobPostingInfo") or {}
        locs = [info.get("location")] + list(info.get("additionalLocations") or [])
        loc_raw = "; ".join(x for x in locs if x) or p.get("locationsText")
        loc = parse_location(loc_raw, normalize_workplace(info.get("remoteType")))
        country = (info.get("jobRequisitionLocation") or {}).get("country") or {}
        loc.country = loc.country or clean(country.get("descriptor"))
        html = info.get("jobDescription")
        return Job(
            job_id=raw.source_id,
            company_name=company.name,
            role_title=clean(info.get("title") or p.get("title")),
            posted_date=parse_date(info.get("startDate")) or raw.listing_posted_date,
            posted_date_raw=info.get("startDate") or p.get("postedOn"),
            closing_date=parse_date(info.get("endDate")),
            closing_date_raw=info.get("endDate"),
            location_raw=loc.raw,
            city=loc.city,
            state=loc.state,
            country=loc.country,
            workplace_type=loc.workplace_type,
            employment_type=normalize_employment_type(info.get("timeType") or p.get("timeType")),
            description_html=html,
            description_text=html_to_text(html),
            apply_url=info.get("externalUrl") or raw.source_url,
            source_platform="Workday",
            source_url=raw.source_url,
        )
